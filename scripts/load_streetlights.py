"""Download the last 2 years of NYC 311 "Street Light Condition" complaints (all five boroughs)
and load them into Supabase, then match each complaint to the street segment it is on.
This is the data behind night mode.

Run from the project folder:
    python scripts/load_streetlights.py

The streetlight_complaints table is dropped and rebuilt on every run, so running it twice is safe.
"""

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from common import (add_map_index, build_map_points, add_segment_columns, allow_public_read, check_ours, drop_if_ours,
                    get_engine, mark_ours, match_to_segments, socrata_download)

SCRIPT = "load_streetlights.py"

API_URL = "https://data.cityofnewyork.us/resource/erm2-nwe9.json"  # 311 Service Requests
TABLE = "streetlight_complaints"
YEARS = 2

COLUMNS = [
    "unique_key", "created_date", "closed_date", "status", "descriptor", "borough",
    "incident_address", "street_name", "cross_street_1", "cross_street_2",
    "resolution_description", "latitude", "longitude",
]
TEXT_COLUMNS = ["status", "descriptor", "borough", "incident_address", "street_name",
                "cross_street_1", "cross_street_2", "resolution_description"]


def download() -> pd.DataFrame:
    since = (date.today() - timedelta(days=365 * YEARS)).isoformat()
    where = (
        "complaint_type = 'Street Light Condition' "
        f"AND created_date >= '{since}T00:00:00' "
        "AND latitude IS NOT NULL AND longitude IS NOT NULL"
    )
    print(f"Downloading 311 streetlight complaints since {since}...")
    return socrata_download(API_URL, COLUMNS, where, id_column="unique_key")


def clean(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.reindex(columns=COLUMNS)
    df["created_date"] = pd.to_datetime(df["created_date"])
    df["closed_date"] = pd.to_datetime(df["closed_date"], errors="coerce")
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    for col in TEXT_COLUMNS:
        df[col] = df[col].str.strip().str.replace(r"\s+", " ", regex=True)
    return df.dropna(subset=["latitude", "longitude"]).drop_duplicates(subset="unique_key")


def load(df: pd.DataFrame, engine) -> None:
    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        check_ours(conn, TABLE, SCRIPT)  # never replace a teammate's table by accident
        df.to_sql("streetlights_staging", conn, if_exists="replace", index=False,
                  method="multi", chunksize=1000)
        drop_if_ours(conn, TABLE, SCRIPT)
        conn.execute(text(f"""
            CREATE TABLE {TABLE} (
                unique_key             TEXT PRIMARY KEY,
                created_date           TIMESTAMP NOT NULL,
                closed_date            TIMESTAMP,
                status                 TEXT,
                descriptor             TEXT,      -- e.g. "Street Light Out"
                borough                TEXT,
                incident_address       TEXT,
                street_name            TEXT,
                cross_street_1         TEXT,
                cross_street_2         TEXT,
                resolution_description TEXT,
                latitude               DOUBLE PRECISION,
                longitude              DOUBLE PRECISION,
                location               geometry(Point, 4326) NOT NULL
            )
        """))
        mark_ours(conn, TABLE, SCRIPT)
        allow_public_read(conn, TABLE)  # the map reads this table with the public key
        conn.execute(text(f"""
            INSERT INTO {TABLE}
            SELECT unique_key, created_date, closed_date, status, descriptor, borough,
                   incident_address, street_name, cross_street_1, cross_street_2,
                   resolution_description, latitude, longitude,
                   ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            FROM streetlights_staging
        """))
        conn.execute(text("DROP TABLE streetlights_staging"))
        conn.execute(text(
            f"CREATE INDEX {TABLE}_location_idx ON {TABLE} USING GIST (location)"))
        add_map_index(conn, TABLE, "unique_key")  # the map's pages (frontend/app.js)
        build_map_points(conn, "lights")  # the whole layer in one request for the map
        add_segment_columns(conn, TABLE)
        conn.execute(text(f"ANALYZE {TABLE}"))

        print("Matching complaints to street segments...")
        match_to_segments(conn, TABLE, key="unique_key")

        size = conn.execute(text(
            "SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar()
    print(f"\nLoaded {len(df):,} complaints into {TABLE}. Database size is now {size}.")


if __name__ == "__main__":
    raw = download()
    lights = clean(raw)
    print(f"{len(raw):,} rows downloaded, {len(lights):,} kept after cleaning.")
    load(lights, get_engine())
