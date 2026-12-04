"""Download the runnable street network for NYC boroughs from OpenStreetMap, load it into
Supabase, and match crashes and streetlight complaints in that borough to their segment.

Load one borough at a time and check the database size in between:
    python scripts/load_street_segments.py Manhattan
    python scripts/load_street_segments.py Brooklyn
    python scripts/load_street_segments.py Queens "The Bronx" "Staten Island"

Each borough replaces only its own rows, so re-running one borough is safe.
"""

import argparse
import time

import osmnx as ox
import pandas as pd
from sqlalchemy import text

from common import (allow_team_read, check_ours, database_size_mb, get_engine,
                    mark_ours, match_to_segments, table_exists)

SCRIPT = "load_street_segments.py"

TABLE = "street_segments"
BOROUGHS = ["Manhattan", "Brooklyn", "Queens", "The Bronx", "Staten Island"]

# Supabase's free plan allows 500 MB. Stop loading new boroughs past this point.
SIZE_LIMIT_MB = 400

# Tables of points (crashes, complaints) that get matched to a street segment, and their key.
POINT_TABLES = {"crashes": "collision_id", "streetlight_complaints": "unique_key",
                "crime_complaints": "complaint_id"}

# Which OpenStreetMap ways count as runnable. This is OSMnx's built-in "walk" filter minus
# its rule that drops streets tagged sidewalk=separate. In Manhattan almost every street has
# that tag (the sidewalks are mapped as their own lines), so the plain "walk" network would
# leave out Chambers Street, 7th Avenue, etc. and keep only their unnamed sidewalks.
# Sidewalks stay in too: many park paths and greenways (East River Esplanade, Brooklyn
# Bridge Promenade...) only connect to the street network through a sidewalk or crosswalk.
RUNNABLE_FILTER = (
    '["highway"]["area"!~"yes"]["access"!~"private"]'
    '["highway"!~"abandoned|bus_guideway|construction|cycleway|motor|no|planned|'
    'platform|proposed|raceway|razed|rest_area|services"]'
    '["foot"!~"no"]["service"!~"private"]'
)

# OSM "highway" types that are paths rather than streets. Runners use them, so they stay in
# street_segments, but crashes and 311 complaints are reported against streets, so a point
# is never matched to one of these (otherwise a crash would snap to the sidewalk next to it).
NOT_A_STREET = {"footway", "path", "steps", "cycleway", "corridor", "elevator",
                "bridleway", "track"}

# The public Overpass servers (where OSMnx gets OpenStreetMap data) are often busy.
# Try each one in turn, waiting a little longer after every failed round.
OVERPASS_URLS = [
    "https://overpass-api.de/api",
    "https://overpass.kumi.systems/api",
    "https://overpass.private.coffee/api",
]
ox.settings.use_cache = True
ox.settings.cache_folder = ".cache/osmnx"  # re-runs reuse the download (.cache is git-ignored)
ox.settings.requests_timeout = 300


# ---------- 1. Download one borough from OpenStreetMap ----------
def download_graph(borough: str):
    print(f"\n=== {borough} ===")
    print("Downloading the street network from OpenStreetMap (can take a few minutes)...")
    last_error = None
    for attempt in range(3):
        for url in OVERPASS_URLS:
            ox.settings.overpass_url = url
            try:
                graph = ox.graph_from_place(f"{borough}, New York, USA",
                                            custom_filter=RUNNABLE_FILTER)
                # OSMnx stores every street twice (one per direction). Runners go either
                # way, so keep one row per block.
                return ox.convert.to_undirected(graph)
            except Exception as error:  # busy server, bad mirror, timeout...
                last_error = error
                print(f"  {url} failed ({type(error).__name__}), trying the next one")
        wait = 30 * 2 ** attempt
        print(f"  all servers failed, waiting {wait} s before trying again")
        time.sleep(wait)
    raise SystemExit(f"Could not download OpenStreetMap data: {last_error}")


# ---------- 2. Turn the graph into table rows ----------
def segment_id(u, v, key) -> str:
    """A stable id for a block: its two OSM end nodes (smaller first) and a tie-breaker.
    It stays the same when the data is reloaded, so links from other tables keep working."""
    a, b = sorted((u, v))
    return f"{a}-{b}-{key}"


def as_text(value):
    """OSM fields can hold a list when a segment was merged from several ways."""
    if isinstance(value, list):
        return "; ".join(str(v) for v in dict.fromkeys(value))
    return None if pd.isna(value) else str(value)


def segment_rows(graph, borough: str) -> pd.DataFrame:
    edges = ox.graph_to_gdfs(graph, nodes=False).reset_index()
    highway_types = edges["highway"].map(lambda h: set(h) if isinstance(h, list) else {h})
    rows = pd.DataFrame({
        "segment_id": [segment_id(u, v, k) for u, v, k in zip(edges["u"], edges["v"], edges["key"])],
        "borough": borough,
        "osm_way_ids": edges["osmid"].map(as_text),
        "name": edges["name"].map(as_text) if "name" in edges else None,
        "highway": edges["highway"].map(as_text),
        "length_m": edges["length"].round(1),
        "is_street": highway_types.map(lambda types: not types <= NOT_A_STREET),
        # The segment's shape as text, rounded to about 1 cm to save space.
        "wkt": edges.geometry.to_wkt(rounding_precision=7),
    })
    rows = rows.drop_duplicates(subset="segment_id")
    print(f"Got {len(rows):,} segments ({rows['is_street'].sum():,} streets, "
          f"{(~rows['is_street']).sum():,} paths and sidewalks).")
    return rows


# ---------- 3. Load into Supabase ----------
def create_table(conn) -> None:
    check_ours(conn, TABLE, SCRIPT)  # never add rows to a table with someone else's design
    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            segment_id   TEXT PRIMARY KEY,   -- "<smaller OSM node>-<larger OSM node>-<key>"
            borough      TEXT NOT NULL,
            osm_way_ids  TEXT,
            name         TEXT,
            highway      TEXT,               -- OSM type, e.g. residential, primary, footway
            length_m     DOUBLE PRECISION,
            is_street    BOOLEAN NOT NULL,   -- false for footpaths, sidewalks, stairs
            geometry     geometry(LineString, 4326) NOT NULL
        )
    """))
    mark_ours(conn, TABLE, SCRIPT)
    allow_team_read(conn, TABLE)  # private, except Luigui's read-only route planner login
    conn.execute(text(
        f"CREATE INDEX IF NOT EXISTS {TABLE}_geometry_idx ON {TABLE} USING GIST (geometry)"))
    # A second spatial index over streets only, for matching crashes and complaints.
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {TABLE}_street_geometry_idx "
                      f"ON {TABLE} USING GIST (geometry) WHERE is_street"))
    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {TABLE}_borough_idx ON {TABLE} (borough)"))


def load(rows: pd.DataFrame, borough: str, engine) -> None:
    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        create_table(conn)
        rows.to_sql("segments_staging", conn, if_exists="replace", index=False,
                    method="multi", chunksize=1000)

        # Unlink points from this borough's old segments, then replace the segments.
        for table in POINT_TABLES:
            if table_exists(conn, table):
                conn.execute(text(f"""
                    UPDATE {table} SET segment_id = NULL, segment_distance_m = NULL
                    WHERE segment_id IN (SELECT segment_id FROM {TABLE} WHERE borough = :b)
                """), {"b": borough})
        conn.execute(text(f"DELETE FROM {TABLE} WHERE borough = :b"), {"b": borough})
        conn.execute(text(f"""
            INSERT INTO {TABLE}
            SELECT segment_id, borough, osm_way_ids, name, highway, length_m, is_street,
                   ST_GeomFromText(wkt, 4326)
            FROM segments_staging
            ON CONFLICT (segment_id) DO NOTHING   -- a block on a borough line is stored once
        """))
        conn.execute(text("DROP TABLE segments_staging"))
        conn.execute(text(f"ANALYZE {TABLE}"))
        print(f"Loaded {len(rows):,} segments for {borough}.")

        print("Matching crashes and complaints to the new segments...")
        for table, key in POINT_TABLES.items():
            match_to_segments(conn, table, key, new_borough=borough)


# ---------- 4. Check the database size ----------
def report_size(engine) -> float:
    with engine.connect() as conn:
        size_mb = database_size_mb(conn)
        if table_exists(conn, TABLE):
            table_mb = conn.execute(text(
                f"SELECT pg_total_relation_size('{TABLE}')")).scalar() / 1e6
            print(f"{TABLE} table: {table_mb:.0f} MB")
            for name, count in conn.execute(text(
                    f"SELECT borough, COUNT(*) FROM {TABLE} GROUP BY 1 ORDER BY 1")):
                print(f"  {name}: {count:,} segments")
    print(f"Whole database: {size_mb:.0f} MB of the 500 MB free limit")
    return size_mb


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("boroughs", nargs="+", choices=BOROUGHS, metavar="BOROUGH",
                        help=f"one or more of: {', '.join(BOROUGHS)}")
    args = parser.parse_args()

    engine = get_engine()
    print("Before loading:")
    size_mb = report_size(engine)
    for borough in args.boroughs:
        if size_mb > SIZE_LIMIT_MB:
            raise SystemExit(f"\nStopping before {borough}: the database is over "
                             f"{SIZE_LIMIT_MB} MB. Free up space before loading more.")
        load(segment_rows(download_graph(borough), borough), borough, engine)
        print(f"After {borough}:")
        size_mb = report_size(engine)
