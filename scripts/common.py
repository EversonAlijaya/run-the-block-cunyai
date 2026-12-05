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

# Read-only database logins teammates use (they can SELECT, nothing else). Loaders that
# rebuild a table give these back their read access, since dropping a table removes it.
READ_ONLY_LOGINS = ["luigui_readonly"]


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


# The database is shared by the whole team. Every table a loader creates gets a comment
# naming that loader, and a loader only drops or changes a table carrying its own name.
def owner_mark(script: str) -> str:
    return f"Loaded by scripts/{script}"


def table_owner(conn, table: str) -> str | None:
    return conn.execute(text("SELECT obj_description(to_regclass(:t), 'pg_class')"),
                        {"t": f"public.{table}"}).scalar()


def check_ours(conn, table: str, script: str) -> None:
    """Stop if `table` exists but another loader (or a person) made it."""
    if table_exists(conn, table) and table_owner(conn, table) != owner_mark(script):
        raise SystemExit(f"A table named {table} already exists and was not made by "
                         f"scripts/{script}. Not touching it: ask who made it, or rename it.")


def drop_if_ours(conn, table: str, script: str) -> None:
    check_ours(conn, table, script)
    conn.execute(text(f"DROP TABLE IF EXISTS {table}"))


def mark_ours(conn, table: str, script: str) -> None:
    conn.execute(text(f"COMMENT ON TABLE {table} IS '{owner_mark(script)}'"))


def allow_team_read(conn, table: str) -> None:
    """Make `table` private: only the loader (the owner) and the teammates' read-only logins
    in READ_ONLY_LOGINS can use it, and those logins can only read.

    Supabase gives the public roles (anon, authenticated) TRUNCATE and other rights on every
    new table, so those are taken away first, and row level security is switched on: anyone
    without a policy then sees 0 rows. Dropping a table removes all of this, so a loader
    calls it after CREATE TABLE. Logins that don't exist in this database are skipped.
    The loaders connect as the table owner, which none of this limits.
    """
    conn.execute(text(f"REVOKE ALL ON {table} FROM anon, authenticated"))
    conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
    for role in READ_ONLY_LOGINS:
        if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
            conn.execute(text(f"GRANT SELECT ON {table} TO {role}"))
            conn.execute(text(f'DROP POLICY IF EXISTS "Route planner can read" ON {table}'))
            conn.execute(text(f'CREATE POLICY "Route planner can read" ON {table} '
                              f"FOR SELECT TO {role} USING (true)"))


def allow_public_read(conn, table: str) -> None:
    """Like allow_team_read, and also let the website read `table` with Supabase's public
    (anon) key. That key is visible to anyone who opens the site, so it may only SELECT."""
    allow_team_read(conn, table)
    conn.execute(text(f"GRANT SELECT ON {table} TO anon, authenticated"))
    conn.execute(text(f'DROP POLICY IF EXISTS "Anyone can read" ON {table}'))
    conn.execute(text(f'CREATE POLICY "Anyone can read" ON {table} '
                      "FOR SELECT TO anon, authenticated USING (true)"))
    conn.execute(text("NOTIFY pgrst, 'reload schema'"))  # tell Supabase's API right away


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


def socrata_download(url: str, columns: list[str], where: str, id_column: str) -> pd.DataFrame:
    """Download every row matching `where`, one page at a time.

    $where and $select run on NYC's server, so only the rows and columns we ask for are sent.
    Each page asks for "the rows after the last id we got" rather than "skip the first N
    rows": on a dataset as big as 311, skipping gets slower with every page and ends in
    timeouts. (Idea from Behruz's load_nyc_points.py.) The ids are text, so the order and
    the ">" are alphabetical; they agree with each other, which is all paging needs.
    """
    pages, last_id, total = [], None, 0
    while True:
        page_where = where if last_id is None else f"({where}) AND {id_column} > '{last_id}'"
        rows = get_json(url, {"$select": ", ".join(columns), "$where": page_where,
                              "$order": id_column, "$limit": PAGE_SIZE})
        if not rows:
            break
        pages.append(pd.DataFrame(rows))
        last_id = rows[-1][id_column]
        total += len(rows)
        print(f"  got {total:,} rows so far")
        if len(rows) < PAGE_SIZE:
            break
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


def add_map_index(conn, table: str, key: str, filter_columns: tuple[str, ...] = ()) -> None:
    """The index the map's heat layers read through (frontend/app.js). The map asks the public
    API for latitude,longitude 1,000 rows at a time, ordered by `key`, with optional filters on
    `filter_columns`. With all of them in the index, a page is read from the index alone: no
    whole-table scan and sort per page, which made pages pass the public role's 3 s statement
    timeout ("canceling statement due to statement timeout") while the map loaded.
    Not a partial index: the API sends filter values as parameters, so Postgres can't always
    tell that a partial index fits. Index-only reads need VACUUM to have run since the load."""
    columns = ", ".join(("latitude", "longitude", *filter_columns))
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_map_idx ON {table} ({key}) INCLUDE ({columns})"))


# ---------- Ready-made point lists for the map ----------
# The map (frontend/app.js) used to page through each layer 1,000 rows at a time: about 160
# requests per page view, which kept Supabase's small free database short of CPU and made
# pages time out. Each loader now stores its layer as one list in map_points, and the map reads
# a layer in one request (falling back to paging if the list is missing).
MAP_POINTS_TABLE = "map_points"
MAP_POINTS_OWNER = "common.py"  # shared by the loaders, so marked as made by this file
INJURY_FILTER = ("number_of_pedestrians_injured > 0 OR number_of_pedestrians_killed > 0 OR "
                 "number_of_cyclist_injured > 0 OR number_of_cyclist_killed > 0")
# Map layer key (LAYERS in frontend/app.js) -> (table, order, filter). The same rows, in the
# same order, as the map's paged requests: the crash filter matches LAYERS[0].filters there.
MAP_LAYERS = {
    "crashes": ("crashes", "collision_id", INJURY_FILTER),
    "lights": ("streetlight_complaints", "unique_key", None),
    "crime": ("crime_complaints", "complaint_id", None),
}


def build_map_points(conn, layer: str) -> None:
    """Store map layer `layer` as one list of [latitude, longitude] pairs in map_points.
    Call it at the end of a load, in the same transaction, so the list is never out of date.
    The numbers are written exactly as the API writes them (no rounding)."""
    table, order, where = MAP_LAYERS[layer]
    if not table_exists(conn, MAP_POINTS_TABLE):
        conn.execute(text(f"""CREATE TABLE {MAP_POINTS_TABLE} (
            layer TEXT PRIMARY KEY,
            point_count INTEGER NOT NULL,
            points JSON NOT NULL,           -- [[lat, lng], ...], ordered like the map's pages
            built_at TIMESTAMPTZ NOT NULL DEFAULT now())"""))
        mark_ours(conn, MAP_POINTS_TABLE, MAP_POINTS_OWNER)
        allow_public_read(conn, MAP_POINTS_TABLE)  # the map reads it with the public key
    else:
        check_ours(conn, MAP_POINTS_TABLE, MAP_POINTS_OWNER)
    conn.execute(text(f"""
        INSERT INTO {MAP_POINTS_TABLE} (layer, point_count, points, built_at)
        SELECT :layer, COUNT(*),
               COALESCE(json_agg(json_build_array(latitude, longitude) ORDER BY {order}), '[]'),
               now()
        FROM {table} WHERE {where or "TRUE"}
        ON CONFLICT (layer) DO UPDATE
        SET point_count = EXCLUDED.point_count, points = EXCLUDED.points, built_at = EXCLUDED.built_at
    """), {"layer": layer})
    count = conn.execute(text(f"SELECT point_count FROM {MAP_POINTS_TABLE} WHERE layer = :l"),
                         {"l": layer}).scalar()
    print(f"  map_points: {layer} list rebuilt ({count:,} points)")


def add_segment_columns(conn, table: str) -> None:
    """Columns every point table has, so it can be matched to street_segments."""
    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS segment_id TEXT"))
    conn.execute(text(
        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS segment_distance_m DOUBLE PRECISION"))
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_segment_idx ON {table} (segment_id)"))
