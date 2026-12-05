"""Download the last 2 years of NYC crashes (all five boroughs) from NYC Open Data and load them
into Supabase, then match each crash to the street segment it happened on.

Run from the project folder:
    python scripts/load_crashes.py

The crashes table is dropped and rebuilt on every run, so running it twice is safe.
Crashes are matched to whatever street segments are loaded; after loading a new borough's
streets, load_street_segments.py matches the crashes in that borough.
"""

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from common import (add_map_index, build_map_points, add_segment_columns, allow_public_read, check_ours, drop_if_ours,
                    get_engine, mark_ours, match_to_segments, socrata_download)

SCRIPT = "load_crashes.py"

API_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.json"
TABLE = "crashes"
YEARS = 2

# Only ask the API for the columns we keep.
COLUMNS = [
    "collision_id", "crash_date", "crash_time", "borough", "latitude", "longitude",
    "on_street_name", "cross_street_name", "off_street_name",
    "number_of_pedestrians_injured", "number_of_pedestrians_killed",
    "number_of_cyclist_injured", "number_of_cyclist_killed",
]
COUNT_COLUMNS = COLUMNS[9:]


# ---------- 1. Download only what we need ----------
def download() -> pd.DataFrame:
    since = (date.today() - timedelta(days=365 * YEARS)).isoformat()
    # No borough filter: crashes with a blank borough are kept too.
    where = (
        f"crash_date >= '{since}T00:00:00' "
        "AND latitude IS NOT NULL AND longitude IS NOT NULL "
        "AND latitude != 0 AND longitude != 0"   # some crashes are wrongly logged at 0, 0
    )
    print(f"Downloading NYC crashes since {since}...")
    return socrata_download(API_URL, COLUMNS, where, id_column="collision_id")


# ---------- 2. Clean ----------
def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.reindex(columns=COLUMNS)  # missing street columns become empty instead of erroring

    df["crash_date"] = pd.to_datetime(df["crash_date"]).dt.date
    df["crash_time"] = pd.to_datetime(df["crash_time"], format="%H:%M", errors="coerce").dt.time
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    for col in COUNT_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    for col in ["borough", "on_street_name", "cross_street_name", "off_street_name"]:
        df[col] = df[col].str.strip().str.replace(r"\s+", " ", regex=True)

    # Drop rows with no location (a backup to the API filter) and any repeated crash.
    df = df.dropna(subset=["latitude", "longitude"])
    df = df.drop_duplicates(subset="collision_id")
    return df


# ---------- 3. Load into Supabase ----------
def load(df: pd.DataFrame, engine) -> None:
    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        check_ours(conn, TABLE, SCRIPT)  # never replace a teammate's table by accident
        # Upload the plain rows into a staging table, 1,000 at a time.
        df.to_sql("crashes_staging", conn, if_exists="replace", index=False,
                  method="multi", chunksize=1000)

        # Build the real table from staging, turning lat/lon into a PostGIS point.
        drop_if_ours(conn, TABLE, SCRIPT)
        conn.execute(text(f"""
            CREATE TABLE {TABLE} (
                collision_id                  TEXT PRIMARY KEY,
                crash_date                    DATE NOT NULL,
                crash_time                    TIME,     -- 00:00 usually means "time unknown"
                borough                       TEXT,     -- sometimes blank in the city's data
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
        mark_ours(conn, TABLE, SCRIPT)
        allow_public_read(conn, TABLE)  # the map reads this table with the public key
        conn.execute(text(f"""
            INSERT INTO {TABLE}
            SELECT collision_id, crash_date, crash_time, borough, latitude, longitude,
                   on_street_name, cross_street_name, off_street_name,
                   number_of_pedestrians_injured, number_of_pedestrians_killed,
                   number_of_cyclist_injured, number_of_cyclist_killed,
                   ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            FROM crashes_staging
        """))
        conn.execute(text("DROP TABLE crashes_staging"))

        # The spatial index, so "crashes near this street" queries are fast.
        conn.execute(text(f"CREATE INDEX crashes_location_idx ON {TABLE} USING GIST (location)"))
        add_map_index(conn, TABLE, "collision_id",  # the map's pages (frontend/app.js)
                      ("number_of_pedestrians_injured", "number_of_pedestrians_killed",
                       "number_of_cyclist_injured", "number_of_cyclist_killed"))
        build_map_points(conn, "crashes")  # the whole layer in one request for the map
        add_segment_columns(conn, TABLE)
        conn.execute(text(f"ANALYZE {TABLE}"))

        print("Matching crashes to street segments...")
        match_to_segments(conn, TABLE, key="collision_id")

        size = conn.execute(text(
            "SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar()
    print(f"\nLoaded {len(df):,} crashes into {TABLE}. Database size is now {size}.")


if __name__ == "__main__":
    raw = download()
    crashes = clean(raw)
    print(f"{len(raw):,} rows downloaded, {len(crashes):,} kept after cleaning.")
    load(crashes, get_engine())
