"""Download the last 12 months of Manhattan crashes from NYC Open Data and load them into Supabase.

Run from the project folder:
    python scripts/load_crashes.py

The crashes table is dropped and rebuilt on every run, so running it twice is safe.
"""

import os
from datetime import date, timedelta

import pandas as pd
import requests
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

API_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.json"
TABLE = "crashes"
PAGE_SIZE = 50_000  # the API sends at most this many rows per request

# Only ask the API for the columns we keep.
COLUMNS = [
    "collision_id", "crash_date", "crash_time", "latitude", "longitude",
    "on_street_name", "cross_street_name", "off_street_name",
    "number_of_pedestrians_injured", "number_of_pedestrians_killed",
    "number_of_cyclist_injured", "number_of_cyclist_killed",
]
COUNT_COLUMNS = COLUMNS[8:]


# ---------- 1. Download only what we need ----------
def download() -> pd.DataFrame:
    since = (date.today() - timedelta(days=365)).isoformat()

    # $where is a filter that runs on NYC's server, so only matching rows are sent to us.
    where = (
        "borough = 'MANHATTAN' "
        f"AND crash_date >= '{since}T00:00:00' "
        "AND latitude IS NOT NULL AND longitude IS NOT NULL "
        "AND latitude != 0 AND longitude != 0"
    )
    print(f"Downloading Manhattan crashes since {since}...")

    pages, offset = [], 0
    while True:
        params = {
            "$select": ", ".join(COLUMNS),
            "$where": where,
            "$order": "collision_id",  # a fixed order so pages don't overlap
            "$limit": PAGE_SIZE,
            "$offset": offset,
        }
        response = requests.get(API_URL, params=params, timeout=120)
        response.raise_for_status()
        rows = response.json()
        if not rows:
            break
        pages.append(pd.DataFrame(rows))
        offset += len(rows)
        print(f"  got {offset} rows so far")

    return pd.concat(pages, ignore_index=True) if pages else pd.DataFrame(columns=COLUMNS)


# ---------- 2. Clean ----------
def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.reindex(columns=COLUMNS)  # missing street columns become empty instead of erroring

    df["crash_date"] = pd.to_datetime(df["crash_date"]).dt.date
    df["crash_time"] = pd.to_datetime(df["crash_time"], format="%H:%M", errors="coerce").dt.time
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    for col in COUNT_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    for col in ["on_street_name", "cross_street_name", "off_street_name"]:
        df[col] = df[col].str.strip().str.replace(r"\s+", " ", regex=True)

    # Drop rows with no location (a backup to the API filter) and any repeated crash.
    df = df.dropna(subset=["latitude", "longitude"])
    df = df.drop_duplicates(subset="collision_id")
    return df


# ---------- 3. Load into Supabase ----------
def get_engine():
    load_dotenv()
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is empty. Add your Supabase connection string to .env.")
    url = url.replace("postgres://", "postgresql+psycopg2://", 1).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    return create_engine(url)


def load(df: pd.DataFrame, engine) -> None:
    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        # Step A: upload the plain rows into a temporary staging table, 1,000 at a time.
        df.to_sql("crashes_staging", conn, if_exists="replace", index=False,
                  method="multi", chunksize=1000)

        # Step B: build the real table from staging, turning lat/lon into a PostGIS point.
        conn.execute(text(f"DROP TABLE IF EXISTS {TABLE}"))
        conn.execute(text(f"""
            CREATE TABLE {TABLE} (
                collision_id                  TEXT PRIMARY KEY,
                crash_date                    DATE NOT NULL,
                crash_time                    TIME,
                latitude                      DOUBLE PRECISION,
                longitude                     DOUBLE PRECISION,
                on_street_name                TEXT,
                cross_street_name             TEXT,
                off_street_name               TEXT,
                number_of_pedestrians_injured INTEGER,
                number_of_pedestrians_killed  INTEGER,
                number_of_cyclist_injured     INTEGER,
                number_of_cyclist_killed      INTEGER,
                location                      geometry(Point, 4326) NOT NULL
            )
        """))
        conn.execute(text(f"""
            INSERT INTO {TABLE}
            SELECT collision_id, crash_date, crash_time, latitude, longitude,
                   on_street_name, cross_street_name, off_street_name,
                   number_of_pedestrians_injured, number_of_pedestrians_killed,
                   number_of_cyclist_injured, number_of_cyclist_killed,
                   ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            FROM crashes_staging
        """))
        conn.execute(text("DROP TABLE crashes_staging"))

        # Step C: the spatial index, so "crashes near this street" queries are fast.
        conn.execute(text(f"CREATE INDEX crashes_location_idx ON {TABLE} USING GIST (location)"))
        conn.execute(text(f"ANALYZE {TABLE}"))  # let Postgres learn about the new data

        count = conn.execute(text(f"SELECT COUNT(*) FROM {TABLE}")).scalar()
    print(f"\nLoaded {count:,} crashes into {TABLE}.")


if __name__ == "__main__":
    raw = download()
    crashes = clean(raw)
    print(f"{len(raw):,} rows downloaded, {len(crashes):,} kept after cleaning.")
    load(crashes, get_engine())
