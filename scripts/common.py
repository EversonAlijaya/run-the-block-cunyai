"""Shared helpers for the data loaders: database connection, NYC Open Data downloads,
and matching crash/complaint points to the street segment they happened on."""

import os
import time

import pandas as pd
import requests
from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text

PAGE_SIZE = 50_000  # NYC Open Data sends at most this many rows per request

# A point farther than this from any street is a bad location, not a real match. Example: 311
# puts complaints filed against "HUDSON RIVER" (from all over Manhattan) at one spot in the
# river. Real off-street crashes (driveways, plazas) are within about 75 m.
MAX_MATCH_DISTANCE_M = 100


# ---------- Database ----------
def get_engine():
    load_dotenv()
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is empty. Add your Supabase connection string to .env.")
    url = url.replace("postgres://", "postgresql+psycopg2://", 1).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    return create_engine(url)


def table_exists(conn, table: str) -> bool:
    return inspect(conn).has_table(table)


def database_size_mb(conn) -> float:
    return conn.execute(text("SELECT pg_database_size(current_database())")).scalar() / 1e6


# ---------- NYC Open Data ----------
def get_json(url: str, params: dict, tries: int = 5):
    """GET with retries: NYC Open Data sometimes answers "Service unavailable" when busy."""
    for attempt in range(tries):
        try:
            response = requests.get(url, params=params, timeout=300)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as error:
            if attempt == tries - 1:
                raise
            wait = 10 * 2 ** attempt
            print(f"  API error ({error.__class__.__name__}), retrying in {wait}s...")
            time.sleep(wait)


def socrata_download(url: str, columns: list[str], where: str, order: str) -> pd.DataFrame:
    """Download every row matching `where`, one page at a time.

    $where and $select run on NYC's server, so only the rows and columns we ask for are sent.
    $order keeps a fixed order so pages never overlap.
    """
    pages, offset = [], 0
    while True:
        params = {"$select": ", ".join(columns), "$where": where, "$order": order,
                  "$limit": PAGE_SIZE, "$offset": offset}
        rows = get_json(url, params)
        if not rows:
            break
        pages.append(pd.DataFrame(rows))
        offset += len(rows)
        print(f"  got {offset:,} rows so far")
    return pd.concat(pages, ignore_index=True) if pages else pd.DataFrame(columns=columns)


# ---------- Matching points to street segments ----------
def match_to_segments(conn, table: str, key: str, new_borough: str | None = None) -> None:
    """Fill in segment_id and segment_distance_m for rows of `table` that don't have one yet.

    If `new_borough` is given, points within 100 m of that borough's streets are re-checked
    too: a Bronx crash by the Harlem River gets matched to a Manhattan street while the Bronx
    isn't loaded, and should move to the Bronx street once it is.

    Each point goes to the nearest *street* (is_street = true), never a footpath or sidewalk,
    so a crash lands on the roadway and not the sidewalk beside it. Points more than
    MAX_MATCH_DISTANCE_M from every loaded street stay unmatched (bad locations, or a
    borough whose streets aren't loaded yet; they are retried after each borough loads).
    """
    if not (table_exists(conn, table) and table_exists(conn, "street_segments")):
        return
    conn.execute(text("SET LOCAL statement_timeout = '20min'"))  # big tables take a while
    conn.execute(text(f"""
        UPDATE {table} AS t
        SET segment_id = m.segment_id, segment_distance_m = m.distance_m
        FROM (
            SELECT p.{key}, nearest.segment_id, nearest.distance_m
            FROM {table} AS p
            CROSS JOIN LATERAL (
                -- The spatial index finds the 5 closest streets fast (distance in degrees),
                -- then we measure those 5 exactly in meters and keep the closest.
                SELECT c.segment_id,
                       ST_Distance(c.geometry::geography, p.location::geography) AS distance_m
                FROM (
                    SELECT s.segment_id, s.geometry
                    FROM street_segments AS s
                    WHERE s.is_street
                    ORDER BY s.geometry <-> p.location
                    LIMIT 5
                ) AS c
                ORDER BY distance_m
                LIMIT 1
            ) AS nearest
            WHERE p.segment_id IS NULL
               OR (CAST(:new_borough AS TEXT) IS NOT NULL AND EXISTS (
                    SELECT 1 FROM street_segments AS b
                    WHERE b.borough = :new_borough AND b.is_street
                      AND ST_DWithin(b.geometry, p.location, 0.0013)))  -- about 100 m
        ) AS m
        WHERE t.{key} = m.{key}
          AND m.distance_m <= {MAX_MATCH_DISTANCE_M}
    """), {"new_borough": new_borough})
    matched, total = conn.execute(text(
        f"SELECT COUNT(segment_id), COUNT(*) FROM {table}")).one()
    print(f"  {table}: {matched:,} of {total:,} matched to a street segment")


def add_segment_columns(conn, table: str) -> None:
    """Columns every point table has, so it can be matched to street_segments."""
    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS segment_id TEXT"))
    conn.execute(text(
        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS segment_distance_m DOUBLE PRECISION"))
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_segment_idx ON {table} (segment_id)"))
