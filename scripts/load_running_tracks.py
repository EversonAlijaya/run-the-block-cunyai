"""Download the NYC Directory of Running Tracks, clean it, and load it into Supabase.

Run from the project folder:
    python scripts/load_running_tracks.py

The running_tracks table is dropped and rebuilt on every run, so running it twice is safe.
"""

import os

import pandas as pd
import requests
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

DATASET_ID = "9ned-hmak"
METADATA_URL = f"https://data.cityofnewyork.us/api/views/{DATASET_ID}.json"
TABLE = "running_tracks"

# The first letter of Prop_ID tells you the borough (from the dataset's description file).
BOROUGHS = {"X": "Bronx", "B": "Brooklyn", "M": "Manhattan", "Q": "Queens", "R": "Staten Island"}


# ---------- 1. Download ----------
def download() -> pd.DataFrame:
    # This dataset has no table on NYC Open Data; its page links to a JSON file on the
    # NYC Parks website. Ask Open Data for that link instead of hard-coding it.
    meta = requests.get(METADATA_URL, timeout=30).json()
    data_url = meta["metadata"]["accessPoints"]["json"]
    print(f"Downloading {meta['name']} from {data_url}")

    rows = requests.get(data_url, timeout=30).json()
    return pd.DataFrame(rows)


# ---------- 2. Look at it ----------
def explore(df: pd.DataFrame) -> None:
    print(f"\n{len(df)} rows, {len(df.columns)} columns")
    print("\nColumns and how many values are missing in each:")
    print(df.isna().sum().to_string())
    print("\nFirst 3 raw rows:")
    print(df.head(3).to_string())


# ---------- 3. Clean ----------
def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns={
        "Prop_ID": "prop_id",
        "Name": "name",
        "Size": "size_raw",
        "RunningTracks_Type": "surface",
        "Location": "location_desc",
        "lat": "lat",
        "lon": "lon",
    })

    # Trim stray spaces from every text column.
    for col in ["prop_id", "name", "size_raw", "surface", "location_desc"]:
        df[col] = df[col].str.strip()

    # Size is text like "0.25 miles", ".12 miles" or "0.1". Pull out just the number.
    df["length_miles"] = pd.to_numeric(
        df["size_raw"].str.extract(r"(\d*\.?\d+)")[0], errors="coerce"
    )

    # Coordinates arrive as text; turn them into numbers (blank -> missing).
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")

    df["borough"] = df["prop_id"].str[0].map(BOROUGHS)

    df = df.drop_duplicates()
    return df[["prop_id", "name", "borough", "surface", "length_miles",
               "location_desc", "lat", "lon"]]


# ---------- 4. Load into Supabase ----------
def get_engine():
    load_dotenv()
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is empty. Add your Supabase connection string to .env.")
    url = url.replace("postgres://", "postgresql+psycopg2://", 1).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    return create_engine(url)


def load(df: pd.DataFrame, engine) -> None:
    with engine.begin() as conn:  # begin() = one transaction: all of it saves, or none does
        conn.execute(text(f"DROP TABLE IF EXISTS {TABLE}"))
        conn.execute(text(f"""
            CREATE TABLE {TABLE} (
                id            SERIAL PRIMARY KEY,
                prop_id       TEXT,
                name          TEXT NOT NULL,
                borough       TEXT,
                surface       TEXT,
                length_miles  NUMERIC,
                location_desc TEXT,
                location      geometry(Point, 4326)
            )
        """))

        # ST_MakePoint builds a map point from (longitude, latitude); 4326 is the
        # standard GPS coordinate system. Rows without coordinates get NULL.
        insert = text(f"""
            INSERT INTO {TABLE} (prop_id, name, borough, surface, length_miles, location_desc, location)
            VALUES (:prop_id, :name, :borough, :surface, :length_miles, :location_desc,
                    CASE WHEN :lon IS NULL OR :lat IS NULL THEN NULL
                         ELSE ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) END)
        """)
        records = df.astype(object).where(df.notna(), None).to_dict("records")
        conn.execute(insert, records)

        # A spatial index makes "find tracks near me" queries fast.
        conn.execute(text(f"CREATE INDEX ON {TABLE} USING GIST (location)"))

    print(f"\nLoaded {len(df)} tracks into {TABLE} "
          f"({df['lat'].notna().sum()} with a location, {df['lat'].isna().sum()} without).")


# ---------- 5. Show the result ----------
def show_first_rows(engine) -> None:
    query = f"""
        SELECT id, name, borough, surface, length_miles,
               ST_AsText(location) AS location
        FROM {TABLE}
        ORDER BY id
        LIMIT 5
    """
    print("\nFirst 5 rows in Supabase:")
    print(pd.read_sql(query, engine).to_string(index=False))


if __name__ == "__main__":
    raw = download()
    explore(raw)
    tracks = clean(raw)
    engine = get_engine()
    load(tracks, engine)
    show_first_rows(engine)
