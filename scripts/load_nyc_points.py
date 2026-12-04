"""Load the last 12 months of NYC crashes and 311 streetlight complaints (all five boroughs)
into Supabase as plain point tables.

Run from the project folder:
    python scripts/load_nyc_points.py

Tables (dropped and rebuilt on every run, so running it twice is safe):
    nyc_crashes                 every crash with a location, last 12 months
    nyc_streetlight_complaints  every 311 "Street Light Condition" complaint with a location,
                                last 12 months

Each row has latitude, longitude and a PostGIS point (`location`). To protect other people's
tables, the script only drops a table it created itself (it marks them with a comment).
"""

import os
import sys
import time
from datetime import date, timedelta

import pandas as pd
import requests
from sqlalchemy import text

# Reuse the crash cleaning and database connection from the Manhattan crash loader.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from load_crashes import COLUMNS as CRASH_COLUMNS, clean as clean_crashes, get_engine  # noqa: E402

DAYS_BACK = 365
PAGE_SIZE = 10_000  # the 311 dataset is huge; smaller pages keep each request fast
CRASHES_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.json"
SERVICE_311_URL = "https://data.cityofnewyork.us/resource/erm2-nwe9.json"
TABLE_MARK = "Loaded by scripts/load_nyc_points.py"

STREETLIGHT_COLUMNS = [
    "unique_key", "created_date", "closed_date", "status", "descriptor", "borough",
    "incident_address", "street_name", "cross_street_1", "cross_street_2",
    "resolution_description", "latitude", "longitude",
]


# ---------- 1. Download ----------
def _get_json(url: str, params: dict, tries: int = 6):
    """GET with retries: NYC Open Data often answers 503 or times out when it is busy."""
    for attempt in range(tries):
        try:
            response = requests.get(url, params=params, timeout=300)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as error:
            if attempt == tries - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"  request failed ({type(error).__name__}), retrying in {wait} s")
            time.sleep(wait)


def download(url: str, columns: list[str], where: str, id_column: str) -> pd.DataFrame:
    """Download every matching row, PAGE_SIZE at a time.

    Pages are "the next rows after the last id we got" instead of "skip N rows": on a
    dataset this size, skipping gets slower and slower and ends in timeouts.
    """
    pages, last_id = [], None
    while True:
        # Both id columns are text on NYC Open Data, so the order and the ">" are
        # alphabetical; they agree with each other, which is all paging needs.
        page_where = where if last_id is None else f"{where} AND {id_column} > '{last_id}'"
        rows = _get_json(url, {"$select": ", ".join(columns), "$where": page_where,
                               "$order": id_column, "$limit": PAGE_SIZE})
        if not rows:
            break
        pages.append(pd.DataFrame(rows))
        last_id = rows[-1][id_column]
        print(f"  got {sum(len(p) for p in pages):,} rows so far")
        if len(rows) < PAGE_SIZE:
            break
    return pd.concat(pages, ignore_index=True) if pages else pd.DataFrame(columns=columns)


def since() -> str:
    return (date.today() - timedelta(days=DAYS_BACK)).isoformat() + "T00:00:00"


def download_crashes() -> pd.DataFrame:
    print(f"Downloading NYC crashes since {since()[:10]}...")
    where = (f"crash_date >= '{since()}' AND latitude IS NOT NULL AND longitude IS NOT NULL "
             "AND latitude != 0 AND longitude != 0")
    raw = download(CRASHES_URL, CRASH_COLUMNS + ["borough"], where, id_column="collision_id")

    crashes = clean_crashes(raw)  # the same cleaning as the Manhattan loader
    borough = raw.drop_duplicates("collision_id").set_index("collision_id")["borough"]
    crashes["borough"] = crashes["collision_id"].map(borough).str.strip()  # often blank in NYPD data
    print(f"  {len(raw):,} downloaded, {len(crashes):,} kept after cleaning")
    return crashes


def download_streetlights() -> pd.DataFrame:
    print(f"Downloading NYC 311 streetlight complaints since {since()[:10]}...")
    where = (f"created_date >= '{since()}' AND complaint_type = 'Street Light Condition' "
             "AND latitude IS NOT NULL AND longitude IS NOT NULL")
    raw = download(SERVICE_311_URL, STREETLIGHT_COLUMNS, where, id_column="unique_key")

    df = raw.reindex(columns=STREETLIGHT_COLUMNS)
    df["created_date"] = pd.to_datetime(df["created_date"])
    df["closed_date"] = pd.to_datetime(df["closed_date"], errors="coerce")
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    for col in ["status", "descriptor", "borough", "incident_address", "street_name",
                "cross_street_1", "cross_street_2", "resolution_description"]:
        df[col] = df[col].str.strip().str.replace(r"\s+", " ", regex=True)
    df = df.dropna(subset=["latitude", "longitude"])
    df = df[(df["latitude"] != 0) & (df["longitude"] != 0)]
    df = df.drop_duplicates(subset="unique_key")
    print(f"  {len(raw):,} downloaded, {len(df):,} kept after cleaning")
    return df


# ---------- 2. Load into Supabase ----------
def drop_if_ours(conn, table: str) -> None:
    """Drop `table` only if this script made it; never drop someone else's table."""
    exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": f"public.{table}"}).scalar()
    if exists is None:
        return
    comment = conn.execute(text("SELECT obj_description(to_regclass(:t), 'pg_class')"),
                           {"t": f"public.{table}"}).scalar()
    if comment != TABLE_MARK:
        raise SystemExit(f"A table named {table} already exists and was not made by this "
                         "script. Not touching it: rename it or pick another table name.")
    conn.execute(text(f"DROP TABLE {table}"))


def load_table(conn, df: pd.DataFrame, table: str, create_sql: str, columns: list[str]) -> None:
    drop_if_ours(conn, table)
    staging = f"{table}_staging"
    df.to_sql(staging, conn, if_exists="replace", index=False, method="multi", chunksize=1000)
    conn.execute(text(create_sql))
    conn.execute(text(f"COMMENT ON TABLE {table} IS '{TABLE_MARK}'"))
    cols = ", ".join(columns)
    conn.execute(text(f"""
        INSERT INTO {table} ({cols}, location)
        SELECT {cols}, ST_SetSRID(ST_MakePoint(longitude, latitude), 4326) FROM {staging}
    """))
    conn.execute(text(f"DROP TABLE {staging}"))
    conn.execute(text(f"CREATE INDEX {table}_location_idx ON {table} USING GIST (location)"))
    conn.execute(text(f"ANALYZE {table}"))


def load(crashes: pd.DataFrame, lights: pd.DataFrame, engine) -> None:
    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        load_table(conn, crashes, "nyc_crashes", """
            CREATE TABLE nyc_crashes (
                collision_id                  TEXT PRIMARY KEY,
                crash_date                    DATE NOT NULL,
                crash_time                    TIME,
                borough                       TEXT,      -- blank for about 1 in 8 crashes
                latitude                      DOUBLE PRECISION NOT NULL,
                longitude                     DOUBLE PRECISION NOT NULL,
                on_street_name                TEXT,
                cross_street_name             TEXT,
                off_street_name               TEXT,
                number_of_pedestrians_injured INTEGER,
                number_of_pedestrians_killed  INTEGER,
                number_of_cyclist_injured     INTEGER,
                number_of_cyclist_killed      INTEGER,
                location                      geometry(Point, 4326) NOT NULL
            )""", CRASH_COLUMNS + ["borough"])
        conn.execute(text("CREATE INDEX nyc_crashes_date_idx ON nyc_crashes (crash_date)"))

        load_table(conn, lights, "nyc_streetlight_complaints", """
            CREATE TABLE nyc_streetlight_complaints (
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
                latitude               DOUBLE PRECISION NOT NULL,
                longitude              DOUBLE PRECISION NOT NULL,
                location               geometry(Point, 4326) NOT NULL
            )""", STREETLIGHT_COLUMNS)
        conn.execute(text("CREATE INDEX nyc_streetlight_complaints_date_idx "
                          "ON nyc_streetlight_complaints (created_date)"))

        counts = {t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
                  for t in ["nyc_crashes", "nyc_streetlight_complaints"]}
    print("\nLoaded into Supabase:")
    for table, count in counts.items():
        print(f"  {table}: {count:,} rows")


if __name__ == "__main__":
    engine = get_engine()  # fail early if .env is missing
    crashes = download_crashes()
    lights = download_streetlights()
    load(crashes, lights, engine)
