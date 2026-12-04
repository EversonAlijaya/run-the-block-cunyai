"""Load the street network, crashes and 311 streetlight complaints around BMCC into Supabase,
and match every crash and complaint to the street segment it happened on.

Run from the project folder:
    python scripts/load_bmcc_area.py             # download, match and load into Supabase
    python scripts/load_bmcc_area.py --dry-run   # download and match only, nothing is written

Tables (running it twice is safe):
    street_segments         one row per block of walkable street, from OpenStreetMap (OSMnx).
                            This table already exists in Supabase with the team's schema; we
                            add or update rows in it (keyed on borough, u, v, key) and never
                            drop it, so segment ids stay the same between runs.
    crashes_near_bmcc       crashes in the last 12 months, with the segment they happened on
    streetlight_complaints  311 "Street Light Condition" complaints, with their segment
                            (these two are dropped and rebuilt on every run)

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
BOROUGHS_URL = "https://data.cityofnewyork.us/resource/gthc-hcne.geojson"  # NYC borough outlines
# Bridges and piers sit over water, just outside every borough outline; give them the nearest
# borough. Anything farther than this from all five boroughs (e.g. New Jersey) is dropped.
MAX_BOROUGH_DISTANCE_M = 500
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


def segment_key(u, v, key) -> str:
    """A text key for an undirected edge, used inside this script to look segments up:
    the same whichever end is listed first. (In the database a segment is its `id`.)"""
    a, b = sorted((u, v))
    return f"{a}-{b}-{key}"


def _as_text(value):
    """OSM fields can hold a list when a segment was merged from several ways."""
    if isinstance(value, list):
        return "; ".join(str(v) for v in dict.fromkeys(value))
    return None if pd.isna(value) else str(value)


def segments_table(graph) -> gpd.GeoDataFrame:
    edges = ox.graph_to_gdfs(graph, nodes=False).reset_index()
    ends = [sorted(pair) for pair in zip(edges["u"], edges["v"])]  # same order every run
    highway_types = edges["highway"].map(lambda h: set(h) if isinstance(h, list) else {h})
    segments = gpd.GeoDataFrame({
        "segment_key": [segment_key(u, v, k) for u, v, k in
                        zip(edges["u"], edges["v"], edges["key"])],
        "u": [a for a, _ in ends],
        "v": [b for _, b in ends],
        "key": edges["key"].astype(int),
        "osmid": edges["osmid"].map(_as_text),
        "name": edges["name"].map(_as_text) if "name" in edges else None,
        "highway": edges["highway"].map(_as_text),
        "length_m": edges["length"].round(1),
        # Not stored (the team's table has no column for it): footpaths, sidewalks and stairs
        # are False, and crashes / complaints are only matched to segments where it is True.
        "is_street": highway_types.map(lambda types: not types <= NOT_A_STREET),
    }, geometry=edges.geometry, crs=edges.crs)
    return add_borough(segments).to_crs(4326)


def add_borough(segments: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Label each segment with the borough it is in (or nearest to, for bridges and piers)."""
    boroughs = gpd.read_file(_get_text(BOROUGHS_URL))[["boroname", "geometry"]]
    boroughs = boroughs.set_crs(4326, allow_override=True).to_crs(segments.crs)
    middles = gpd.GeoDataFrame(geometry=segments.geometry.interpolate(0.5, normalized=True),
                               crs=segments.crs)
    nearest = gpd.sjoin_nearest(middles, boroughs, how="left",
                                max_distance=MAX_BOROUGH_DISTANCE_M)
    nearest = nearest[~nearest.index.duplicated()]  # a tie between two boroughs: keep one
    segments = segments.copy()
    segments["borough"] = nearest["boroname"]
    outside = segments["borough"].isna()
    if outside.any():
        print(f"  dropped {outside.sum()} segments outside New York City")
    return segments[~outside]


# ---------- 2. NYC Open Data downloads ----------
def _get_json(url: str, params: dict, tries: int = 5):
    return _get(url, params, tries).json()


def _get_text(url: str, tries: int = 5) -> str:
    return _get(url, None, tries).text


def _get(url: str, params, tries: int = 5) -> requests.Response:
    """GET with retries: NYC Open Data sometimes answers 503 when it is busy."""
    for attempt in range(tries):
        try:
            response = requests.get(url, params=params, timeout=120)
            response.raise_for_status()
            return response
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
    """Add segment_key and segment_distance_m (metres from the point to that segment)."""
    street_keys = set(segments.loc[segments["is_street"], "segment_key"])
    streets_only = graph.edge_subgraph(
        [(u, v, k) for u, v, k in graph.edges(keys=True) if segment_key(u, v, k) in street_keys])

    # The graph is in metres (projected), so project the points the same way.
    xy = gpd.GeoSeries(gpd.points_from_xy(points["longitude"], points["latitude"]),
                       crs=4326).to_crs(graph.graph["crs"])
    nearest, distances = ox.distance.nearest_edges(streets_only, xy.x, xy.y, return_dist=True)

    points = points.copy()
    points["segment_key"] = [segment_key(u, v, k) for u, v, k in nearest]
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
    print(f"\n{name}: {len(points):,} matched to {points['segment_key'].nunique():,} segments; "
          f"distance to segment median {d.median():.1f} m, 95th pct {d.quantile(.95):.1f} m, "
          f"max {d.max():.1f} m")
    top = (points.groupby("segment_key").size().rename("count").sort_values(ascending=False)
           .head(5).to_frame().join(segments.set_index("segment_key")["name"]))
    print(top.to_string())


# ---------- 4. Load into Supabase ----------
def load(segments: gpd.GeoDataFrame, crashes: pd.DataFrame, lights: pd.DataFrame,
         engine) -> None:
    seg_cols = ["borough", "u", "v", "key", "osmid", "name", "highway", "length_m"]
    seg_rows = pd.DataFrame(segments[seg_cols])
    seg_rows["wkt"] = segments.geometry.to_wkt()

    # Each point gets its segment's (borough, u, v, key), which the database turns into an id.
    seg_lookup = segments.set_index("segment_key")[["borough", "u", "v", "key"]].add_prefix("seg_")
    crashes = crashes.join(seg_lookup, on="segment_key").drop(columns="segment_key")
    lights = lights.join(seg_lookup, on="segment_key").drop(columns="segment_key")

    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        # --- street_segments: the team's existing table. Add new segments, update known ones.
        # Never drop it: it holds a teammate's citywide segments too.
        seg_rows.to_sql("segments_staging", conn, if_exists="replace", index=False,
                        method="multi", chunksize=1000)
        conn.execute(text("""
            INSERT INTO street_segments (borough, u, v, key, osmid, name, highway, length_m, geom)
            SELECT borough, u, v, key, osmid, name, highway, length_m,
                   ST_SetSRID(ST_GeomFromText(wkt), 4326)
            FROM segments_staging
            ON CONFLICT (borough, u, v, key) DO UPDATE SET
                osmid = EXCLUDED.osmid, name = EXCLUDED.name, highway = EXCLUDED.highway,
                length_m = EXCLUDED.length_m, geom = EXCLUDED.geom
        """))
        conn.execute(text("DROP TABLE segments_staging"))

        # The point tables are ours, so they are rebuilt from scratch.
        for table in ["crashes_near_bmcc", "streetlight_complaints"]:
            conn.execute(text(f"DROP TABLE IF EXISTS {table}"))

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
                segment_id                    BIGINT NOT NULL REFERENCES street_segments (id),
                segment_distance_m            DOUBLE PRECISION,
                location                      geometry(Point, 4326) NOT NULL
            )
        """))
        conn.execute(text(f"""
            INSERT INTO crashes_near_bmcc
            SELECT st.collision_id, st.crash_date, st.crash_time, st.latitude, st.longitude,
                   st.on_street_name, st.cross_street_name, st.off_street_name,
                   st.number_of_pedestrians_injured, st.number_of_pedestrians_killed,
                   st.number_of_cyclist_injured, st.number_of_cyclist_killed,
                   s.id, st.segment_distance_m,
                   ST_SetSRID(ST_MakePoint(st.longitude, st.latitude), 4326)
            FROM crashes_staging st {JOIN_SEGMENT}
        """))
        _check_all_copied(conn, "crashes_staging", "crashes_near_bmcc")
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
                segment_id             BIGINT NOT NULL REFERENCES street_segments (id),
                segment_distance_m     DOUBLE PRECISION,
                location               geometry(Point, 4326) NOT NULL
            )
        """))
        conn.execute(text(f"""
            INSERT INTO streetlight_complaints
            SELECT st.unique_key, st.created_date, st.closed_date, st.status, st.descriptor,
                   st.incident_address, st.street_name, st.cross_street_1, st.cross_street_2,
                   st.resolution_description, st.latitude, st.longitude,
                   s.id, st.segment_distance_m,
                   ST_SetSRID(ST_MakePoint(st.longitude, st.latitude), 4326)
            FROM lights_staging st {JOIN_SEGMENT}
        """))
        _check_all_copied(conn, "lights_staging", "streetlight_complaints")
        conn.execute(text("DROP TABLE lights_staging"))

        # Indexes for "what happened on this segment" and "what is near me" queries.
        for table in ["crashes_near_bmcc", "streetlight_complaints"]:
            conn.execute(text(f"CREATE INDEX {table}_segment_idx ON {table} (segment_id)"))
            conn.execute(text(f"CREATE INDEX {table}_location_idx ON {table} USING GIST (location)"))
        for table in ["street_segments", "crashes_near_bmcc", "streetlight_complaints"]:
            conn.execute(text(f"ANALYZE {table}"))

        counts = {t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
                  for t in ["street_segments", "crashes_near_bmcc", "streetlight_complaints"]}
    print(f"\nLoaded into Supabase ({len(seg_rows):,} segments added or updated):")
    for table, count in counts.items():
        print(f"  {table}: {count:,} rows")


# Find each staged point's segment id from the (borough, u, v, key) it was matched to.
JOIN_SEGMENT = """JOIN street_segments s
    ON s.borough = st.seg_borough AND s.u = st.seg_u AND s.v = st.seg_v AND s.key = st.seg_key"""


def _check_all_copied(conn, staging: str, table: str) -> None:
    """A row whose segment was not found would be silently skipped by the JOIN; stop instead."""
    staged = conn.execute(text(f"SELECT COUNT(*) FROM {staging}")).scalar()
    copied = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
    if staged != copied:
        raise RuntimeError(f"{table}: only {copied} of {staged} rows found their segment; "
                           "nothing was saved")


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
