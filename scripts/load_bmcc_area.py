"""Load the street network, crashes and 311 streetlight complaints around BMCC into Supabase,
and match every crash and complaint to the street segment it happened on.

Run from the project folder:
    python scripts/load_bmcc_area.py             # download, match and load into Supabase
    python scripts/load_bmcc_area.py --dry-run   # download and match only, nothing is written

Tables built (each one is dropped and rebuilt on every run, so running it twice is safe):
    street_segments         one row per block of walkable street, from OpenStreetMap (OSMnx)
    crashes_near_bmcc       crashes in the last 12 months, with the segment they happened on
    streetlight_complaints  311 "Street Light Condition" complaints, with their segment

The Manhattan-wide `crashes` table from load_crashes.py is not touched.
"""

import os
import sys
import time
from datetime import date, timedelta

import geopandas as gpd
import osmnx as ox
import pandas as pd
import requests
from sqlalchemy import text

# Reuse the crash cleaning and database connection from the Manhattan crash loader.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from load_crashes import COLUMNS as CRASH_COLUMNS, clean as clean_crashes, get_engine  # noqa: E402

# ---------- Settings ----------
# Borough of Manhattan Community College, 199 Chambers Street.
BMCC_LAT, BMCC_LON = 40.7180, -74.0119
RADIUS_M = 1500   # about a mile: the area we load around campus
DAYS_BACK = 365   # how far back to look for crashes and complaints
# A point farther than this from any street is a bad location, not a real match. Example: 311
# puts complaints filed against "HUDSON RIVER" (from all over Manhattan) at one spot in the
# river. Real off-street crashes (driveways, plazas) are within about 75 m.
MAX_MATCH_DISTANCE_M = 100

CRASHES_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.json"
SERVICE_311_URL = "https://data.cityofnewyork.us/resource/erm2-nwe9.json"
PAGE_SIZE = 50_000

# The public Overpass servers (where OSMnx gets OpenStreetMap data) are often busy.
# Try each one in turn, waiting a little longer after every failed round.
OVERPASS_URLS = [
    "https://overpass-api.de/api",
    "https://overpass.kumi.systems/api",
    "https://overpass.private.coffee/api",
]
ox.settings.cache_folder = ".cache/osmnx"  # re-runs reuse the download (.cache is git-ignored)
ox.settings.requests_timeout = 300

# Which OpenStreetMap ways count as runnable. This is OSMnx's built-in "walk" filter minus
# its rule that drops streets tagged sidewalk=separate. In Manhattan almost every street has
# that tag (the sidewalks are mapped as their own lines), so the plain "walk" network would
# leave out Chambers Street, Church Street, etc. and keep only their sidewalks.
RUNNABLE_FILTER = (
    '["highway"]["area"!~"yes"]["access"!~"private"]'
    '["highway"!~"abandoned|bus_guideway|construction|cycleway|motor|no|planned|'
    'platform|proposed|raceway|razed|rest_area|services"]'
    '["foot"!~"no"]["service"!~"private"]'
)

# OSM "highway" types that are paths rather than streets. Runners use them, so they stay in
# street_segments, but crashes and 311 complaints are reported against streets, so we never
# match a point to one of these (otherwise a crash would snap to the sidewalk next to it).
NOT_A_STREET = {"footway", "path", "steps", "cycleway", "corridor", "elevator",
                "bridleway", "track"}

STREETLIGHT_COLUMNS = [
    "unique_key", "created_date", "closed_date", "status", "descriptor",
    "incident_address", "street_name", "cross_street_1", "cross_street_2",
    "resolution_description", "latitude", "longitude",
]


# ---------- 1. Street segments from OpenStreetMap ----------
def download_street_graph():
    """The walkable street network around BMCC, one edge per segment, in metres."""
    print(f"Downloading the OpenStreetMap walking network within {RADIUS_M} m of BMCC...")
    last_error = None
    for attempt in range(3):
        for url in OVERPASS_URLS:
            ox.settings.overpass_url = url
            try:
                # A little extra distance so points at the edge of the circle still
                # have their street in the graph.
                graph = ox.graph_from_point((BMCC_LAT, BMCC_LON), dist=RADIUS_M + 150,
                                            custom_filter=RUNNABLE_FILTER)
                # The walk network has every street twice (one per direction).
                # Undirected = one row per block, which is what we want to score.
                return ox.project_graph(ox.convert.to_undirected(graph))
            except Exception as error:  # busy server, bad mirror, timeout...
                last_error = error
                print(f"  {url} failed ({type(error).__name__}), trying the next one")
        wait = 30 * 2 ** attempt
        print(f"  all servers failed, waiting {wait} s before trying again")
        time.sleep(wait)
    raise SystemExit(f"Could not download OpenStreetMap data: {last_error}")


def segment_id(u, v, key) -> str:
    """A stable id for an undirected edge: the same whichever end is listed first."""
    a, b = sorted((u, v))
    return f"{a}-{b}-{key}"


def _as_text(value):
    """OSM fields can hold a list when a segment was merged from several ways."""
    if isinstance(value, list):
        return "; ".join(str(v) for v in dict.fromkeys(value))
    return None if pd.isna(value) else str(value)


def segments_table(graph) -> gpd.GeoDataFrame:
    edges = ox.graph_to_gdfs(graph, nodes=False).reset_index()
    edges["segment_id"] = [segment_id(u, v, k) for u, v, k in
                           zip(edges["u"], edges["v"], edges["key"])]
    highway_types = edges["highway"].map(lambda h: set(h) if isinstance(h, list) else {h})
    segments = gpd.GeoDataFrame({
        "segment_id": edges["segment_id"],
        "osm_way_ids": edges["osmid"].map(_as_text),
        "name": edges["name"].map(_as_text) if "name" in edges else None,
        "highway": edges["highway"].map(_as_text),
        "length_m": edges["length"].round(1),
        "is_street": highway_types.map(lambda types: not types <= NOT_A_STREET),
    }, geometry=edges.geometry, crs=edges.crs).to_crs(4326)
    return segments


# ---------- 2. NYC Open Data downloads ----------
def _get_json(url: str, params: dict, tries: int = 5):
    """GET with retries: NYC Open Data sometimes answers 503 when it is busy."""
    for attempt in range(tries):
        try:
            response = requests.get(url, params=params, timeout=120)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as error:
            if attempt == tries - 1:
                raise
            wait = 5 * 2 ** attempt
            print(f"  request failed ({error}), retrying in {wait} s")
            time.sleep(wait)


def socrata_download(url: str, columns: list[str], where: str, order: str) -> pd.DataFrame:
    """Download every row matching `where`, a page at a time."""
    pages, offset = [], 0
    while True:
        params = {"$select": ", ".join(columns), "$where": where, "$order": order,
                  "$limit": PAGE_SIZE, "$offset": offset}
        rows = _get_json(url, params)
        if not rows:
            break
        pages.append(pd.DataFrame(rows))
        offset += len(rows)
        print(f"  got {offset} rows so far")
    return pd.concat(pages, ignore_index=True) if pages else pd.DataFrame(columns=columns)


def near_bmcc_since(date_column: str) -> str:
    since = (date.today() - timedelta(days=DAYS_BACK)).isoformat()
    # within_circle runs on NYC's server, so only rows near BMCC are sent to us.
    return (f"within_circle(location, {BMCC_LAT}, {BMCC_LON}, {RADIUS_M}) "
            f"AND {date_column} >= '{since}T00:00:00'")


def download_crashes() -> pd.DataFrame:
    print("Downloading crashes near BMCC...")
    raw = socrata_download(CRASHES_URL, CRASH_COLUMNS, near_bmcc_since("crash_date"),
                           order="collision_id")
    crashes = clean_crashes(raw)
    print(f"  {len(raw):,} downloaded, {len(crashes):,} kept after cleaning")
    return crashes


def download_streetlights() -> pd.DataFrame:
    print("Downloading 311 streetlight complaints near BMCC...")
    where = near_bmcc_since("created_date") + " AND complaint_type = 'Street Light Condition'"
    raw = socrata_download(SERVICE_311_URL, STREETLIGHT_COLUMNS, where, order="unique_key")

    df = raw.reindex(columns=STREETLIGHT_COLUMNS)
    df["created_date"] = pd.to_datetime(df["created_date"])
    df["closed_date"] = pd.to_datetime(df["closed_date"], errors="coerce")
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    for col in ["status", "descriptor", "incident_address", "street_name",
                "cross_street_1", "cross_street_2", "resolution_description"]:
        df[col] = df[col].str.strip().str.replace(r"\s+", " ", regex=True)
    df = df.dropna(subset=["latitude", "longitude"]).drop_duplicates(subset="unique_key")
    print(f"  {len(raw):,} downloaded, {len(df):,} kept after cleaning")
    return df


# ---------- 3. Match each point to a street segment ----------
def match_to_segments(points: pd.DataFrame, graph, segments: gpd.GeoDataFrame) -> pd.DataFrame:
    """Add segment_id and segment_distance_m (metres from the point to that segment)."""
    street_ids = set(segments.loc[segments["is_street"], "segment_id"])
    streets_only = graph.edge_subgraph(
        [(u, v, k) for u, v, k in graph.edges(keys=True) if segment_id(u, v, k) in street_ids])

    # The graph is in metres (projected), so project the points the same way.
    xy = gpd.GeoSeries(gpd.points_from_xy(points["longitude"], points["latitude"]),
                       crs=4326).to_crs(graph.graph["crs"])
    nearest, distances = ox.distance.nearest_edges(streets_only, xy.x, xy.y, return_dist=True)

    points = points.copy()
    points["segment_id"] = [segment_id(u, v, k) for u, v, k in nearest]
    points["segment_distance_m"] = pd.Series(distances, index=points.index).round(1)
    return points


def drop_unmatched(name: str, points: pd.DataFrame) -> pd.DataFrame:
    too_far = points["segment_distance_m"] > MAX_MATCH_DISTANCE_M
    if too_far.any():
        print(f"  {name}: dropped {too_far.sum()} rows more than {MAX_MATCH_DISTANCE_M} m "
              f"from any street (bad locations)")
    return points[~too_far]


def report_match(name: str, points: pd.DataFrame, segments: gpd.GeoDataFrame) -> None:
    d = points["segment_distance_m"]
    print(f"\n{name}: {len(points):,} matched to {points['segment_id'].nunique():,} segments; "
          f"distance to segment median {d.median():.1f} m, 95th pct {d.quantile(.95):.1f} m, "
          f"max {d.max():.1f} m")
    top = (points.groupby("segment_id").size().rename("count").sort_values(ascending=False)
           .head(5).to_frame().join(segments.set_index("segment_id")["name"]))
    print(top.to_string())


# ---------- 4. Load into Supabase ----------
def load(segments: gpd.GeoDataFrame, crashes: pd.DataFrame, lights: pd.DataFrame,
         engine) -> None:
    seg_rows = pd.DataFrame(segments.drop(columns="geometry"))
    seg_rows["wkt"] = segments.geometry.to_wkt()

    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        # Point tables first: they point at street_segments.
        for table in ["crashes_near_bmcc", "streetlight_complaints", "street_segments"]:
            conn.execute(text(f"DROP TABLE IF EXISTS {table}"))

        # --- street_segments ---
        seg_rows.to_sql("segments_staging", conn, if_exists="replace", index=False,
                        method="multi", chunksize=1000)
        conn.execute(text("""
            CREATE TABLE street_segments (
                segment_id   TEXT PRIMARY KEY,   -- "<smaller OSM node>-<larger OSM node>-<key>"
                osm_way_ids  TEXT,
                name         TEXT,
                highway      TEXT,               -- OSM street type, e.g. residential, footway
                length_m     DOUBLE PRECISION,
                is_street    BOOLEAN NOT NULL,   -- false for footpaths, sidewalks, stairs
                geometry     geometry(LineString, 4326) NOT NULL
            )
        """))
        conn.execute(text("""
            INSERT INTO street_segments
            SELECT segment_id, osm_way_ids, name, highway, length_m, is_street,
                   ST_SetSRID(ST_GeomFromText(wkt), 4326)
            FROM segments_staging
        """))
        conn.execute(text("DROP TABLE segments_staging"))
        conn.execute(text(
            "CREATE INDEX street_segments_geometry_idx ON street_segments USING GIST (geometry)"))

        # --- crashes_near_bmcc ---
        crashes.to_sql("crashes_staging", conn, if_exists="replace", index=False,
                       method="multi", chunksize=1000)
        conn.execute(text("""
            CREATE TABLE crashes_near_bmcc (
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
                segment_id                    TEXT NOT NULL REFERENCES street_segments,
                segment_distance_m            DOUBLE PRECISION,
                location                      geometry(Point, 4326) NOT NULL
            )
        """))
        conn.execute(text("""
            INSERT INTO crashes_near_bmcc
            SELECT collision_id, crash_date, crash_time, latitude, longitude,
                   on_street_name, cross_street_name, off_street_name,
                   number_of_pedestrians_injured, number_of_pedestrians_killed,
                   number_of_cyclist_injured, number_of_cyclist_killed,
                   segment_id, segment_distance_m,
                   ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            FROM crashes_staging
        """))
        conn.execute(text("DROP TABLE crashes_staging"))

        # --- streetlight_complaints ---
        lights.to_sql("lights_staging", conn, if_exists="replace", index=False,
                      method="multi", chunksize=1000)
        conn.execute(text("""
            CREATE TABLE streetlight_complaints (
                unique_key             TEXT PRIMARY KEY,
                created_date           TIMESTAMP NOT NULL,
                closed_date            TIMESTAMP,
                status                 TEXT,
                descriptor             TEXT,      -- e.g. "Street Light Out"
                incident_address       TEXT,
                street_name            TEXT,
                cross_street_1         TEXT,
                cross_street_2         TEXT,
                resolution_description TEXT,
                latitude               DOUBLE PRECISION,
                longitude              DOUBLE PRECISION,
                segment_id             TEXT NOT NULL REFERENCES street_segments,
                segment_distance_m     DOUBLE PRECISION,
                location               geometry(Point, 4326) NOT NULL
            )
        """))
        conn.execute(text("""
            INSERT INTO streetlight_complaints
            SELECT unique_key, created_date, closed_date, status, descriptor,
                   incident_address, street_name, cross_street_1, cross_street_2,
                   resolution_description, latitude, longitude,
                   segment_id, segment_distance_m,
                   ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            FROM lights_staging
        """))
        conn.execute(text("DROP TABLE lights_staging"))

        # Indexes for "what happened on this segment" and "what is near me" queries.
        for table in ["crashes_near_bmcc", "streetlight_complaints"]:
            conn.execute(text(f"CREATE INDEX {table}_segment_idx ON {table} (segment_id)"))
            conn.execute(text(f"CREATE INDEX {table}_location_idx ON {table} USING GIST (location)"))
        for table in ["street_segments", "crashes_near_bmcc", "streetlight_complaints"]:
            conn.execute(text(f"ANALYZE {table}"))

        counts = {t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
                  for t in ["street_segments", "crashes_near_bmcc", "streetlight_complaints"]}
    print("\nLoaded into Supabase:")
    for table, count in counts.items():
        print(f"  {table}: {count:,} rows")


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    engine = None if dry_run else get_engine()  # fail early if .env is missing

    graph = download_street_graph()
    segments = segments_table(graph)
    print(f"  {len(segments):,} segments ({segments['is_street'].sum():,} streets, "
          f"{(~segments['is_street']).sum():,} footpaths/sidewalks)")

    crashes = match_to_segments(download_crashes(), graph, segments)
    lights = match_to_segments(download_streetlights(), graph, segments)
    crashes = drop_unmatched("Crashes", crashes)
    lights = drop_unmatched("Streetlight complaints", lights)
    report_match("Crashes", crashes, segments)
    report_match("Streetlight complaints", lights, segments)

    if dry_run:
        print("\n--dry-run: nothing was written to the database.")
    else:
        load(segments, crashes, lights, engine)
