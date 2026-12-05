"""Get the street, crash and streetlight data that the risk model and router use.

Real data comes from the team's Supabase tables (see the README's "Data" section):
    street_segments         segment_id ("<small OSM node>-<large OSM node>-<key>"), borough,
                            name, highway, length_m, is_street, geometry
    crashes                 NYPD crashes, last 2 years, with segment_id already matched
    streetlight_complaints  311 "Street Light Condition", last 2 years, with segment_id
Only points with a segment_id in the loaded boroughs are used. Nothing is written to the
shared database.

Which boroughs to load: RTB_BOROUGHS in .env, e.g. "Manhattan" (default), "Manhattan,Brooklyn"
or "all". The first load is cached in .cache/ (git-ignored), so the app starts fast and still
works if the database or the Wi-Fi goes down during the demo.

`synthetic_city()` builds a small fake Manhattan grid for tests and for working offline.
"""

from __future__ import annotations

import os
import pickle
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString

CACHE_DIR = Path(".cache")
# Spelled the way load_street_segments.py stores them.
BOROUGHS = ["Manhattan", "Brooklyn", "Queens", "The Bronx", "Staten Island"]
ALIASES = {b.lower(): b for b in BOROUGHS} | {"bronx": "The Bronx"}


@dataclass
class CityData:
    # segment_id, u, v, key, borough, name, highway, length_m, is_street, geometry (EPSG:4326)
    segments: gpd.GeoDataFrame
    # segment_id, crash_date, crash_time, number_of_{pedestrians,cyclist}_{injured,killed}
    crashes: pd.DataFrame
    # segment_id, created_date, closed_date, descriptor
    lights: pd.DataFrame
    source: str = "database"
    # name, lat, lon of NYC Parks running tracks (optional)
    tracks: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["name", "lat", "lon"]))
    # segment_id, complaint_date, complaint_time, offense: reported violent crime (optional)
    crimes: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(
        columns=["segment_id", "complaint_date", "complaint_time", "offense"]))


def split_segment_id(segments: pd.DataFrame) -> pd.DataFrame:
    """Add u, v, key (the OSM node ids and edge key) from segment_id "u-v-key"."""
    parts = segments["segment_id"].str.split("-", expand=True)
    return segments.assign(u=parts[0].astype("int64"), v=parts[1].astype("int64"),
                           key=parts[2].astype("int64"))


# ---------- Real data ----------
_ENGINES: dict[str, object] = {}
_ENGINE_LOCK = threading.Lock()


def get_engine():
    """One shared connection pool per database, holding at most 3 connections.

    Supabase's session pooler lets each database user keep only 15 connections open. Making a
    new engine for every area left one connection open per area, so after about 15 different
    start addresses every new address failed with "max clients reached" (Dec 4, 2026)."""
    from dotenv import load_dotenv
    from sqlalchemy import create_engine

    load_dotenv()
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is empty. Add your Supabase connection string to .env.")
    url = url.replace("postgres://", "postgresql+psycopg2://", 1).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    with _ENGINE_LOCK:
        if url not in _ENGINES:
            # Supabase keeps PostGIS (ST_MakeEnvelope etc.) in the "extensions" schema; new
            # roles don't search it by default, so ask for it on every connection.
            _ENGINES[url] = create_engine(
                url, pool_pre_ping=True, pool_size=2, max_overflow=1, pool_timeout=30,
                pool_recycle=300, connect_args={"options": "-c search_path=public,extensions"})
        return _ENGINES[url]


def boroughs_setting() -> list[str] | None:
    """Boroughs to preload from RTB_BOROUGHS; None = all of NYC. Only used when preloading
    (rtb.planner.prepare with RTB_BOROUGHS set); by default the planner loads the area
    around each start point instead."""
    from dotenv import load_dotenv

    load_dotenv()
    raw = os.getenv("RTB_BOROUGHS", "Manhattan").strip()
    if raw.lower() == "all":
        return None
    chosen, unknown = [], []
    for b in (x.strip() for x in raw.split(",") if x.strip()):
        (chosen if b.lower() in ALIASES else unknown).append(ALIASES.get(b.lower(), b))
    if unknown:
        raise RuntimeError(f"RTB_BOROUGHS has unknown borough(s) {unknown}; use {BOROUGHS} or 'all'.")
    return chosen


def load_from_db(engine=None, boroughs: list[str] | None = None) -> CityData:
    from sqlalchemy import text

    engine = engine or get_engine()
    where, params = "", {}
    if boroughs:
        where = "WHERE borough = ANY(:boroughs)"
        params = {"boroughs": boroughs}
    segments = gpd.read_postgis(
        text(f"""SELECT segment_id, borough, name, highway, length_m, is_street, geometry
                 FROM street_segments {where}"""),
        engine, geom_col="geometry", params=params)
    if segments.empty:
        raise RuntimeError(f"street_segments has no rows for {boroughs or 'any borough'}. "
                           "Run scripts/load_street_segments.py for it first.")
    segments = split_segment_id(segments)

    # Only points matched to a segment in the loaded boroughs.
    seg_filter = (f"segment_id IN (SELECT segment_id FROM street_segments {where})"
                  if boroughs else "segment_id IS NOT NULL")
    crashes = pd.read_sql(text(f"""
        SELECT collision_id, segment_id, crash_date, crash_time,
               number_of_pedestrians_injured, number_of_pedestrians_killed,
               number_of_cyclist_injured, number_of_cyclist_killed
        FROM crashes WHERE {seg_filter}"""), engine, params=params)
    lights = pd.read_sql(text(f"""
        SELECT unique_key, segment_id, created_date, closed_date, descriptor
        FROM streetlight_complaints WHERE {seg_filter}"""), engine, params=params)
    tracks = _read_tracks(engine, "", {})
    crimes = _read_crimes(engine, f"WHERE {seg_filter}", params)
    return CityData(segments=segments, crashes=crashes, lights=lights, tracks=tracks, crimes=crimes,
                    source=f"database ({', '.join(boroughs) if boroughs else 'all of NYC'})")


def _read_tracks(engine, where_sql: str, params: dict) -> pd.DataFrame:
    """Running tracks (scripts/load_running_tracks.py), if that table exists."""
    from sqlalchemy import text
    try:
        return pd.read_sql(text(f"""SELECT name, ST_Y(location) AS lat, ST_X(location) AS lon
                                    FROM running_tracks WHERE location IS NOT NULL {where_sql}"""),
                           engine, params=params)
    except Exception:  # table missing or different shape: tracks are a bonus, not required
        return pd.DataFrame(columns=["name", "lat", "lon"])


def _read_crimes(engine, where_sql: str, params: dict) -> pd.DataFrame:
    """Reported violent crime matched to streets (scripts/load_crime.py), or an empty table if
    it isn't loaded or readable yet: crime is an extra layer, routes work without it."""
    from sqlalchemy import text

    try:
        return pd.read_sql(text(f"""SELECT segment_id, complaint_date, complaint_time, offense
                                    FROM crime_complaints {where_sql}"""), engine, params=params)
    except Exception as error:
        print(f"[rtb.data] no crime layer: {type(error).__name__}: {error}")
        return pd.DataFrame(columns=["segment_id", "complaint_date", "complaint_time", "offense"])


def load_area(lat: float, lon: float, radius_m: float, engine=None) -> CityData:
    """Step 17: only the streets within radius_m of a start point, with their crashes and
    complaints. Fast and small, and works anywhere in NYC that has streets loaded."""
    from sqlalchemy import text

    engine = engine or get_engine()
    d_lat = radius_m / 111_000
    d_lon = radius_m / (111_320 * np.cos(np.radians(lat)))
    box = {k: float(v) for k, v in {"x0": lon - d_lon, "y0": lat - d_lat,
                                    "x1": lon + d_lon, "y1": lat + d_lat}.items()}
    env = "ST_MakeEnvelope(:x0, :y0, :x1, :y1, 4326)"
    segments = gpd.read_postgis(
        text(f"""SELECT segment_id, borough, name, highway, length_m, is_street, geometry
                 FROM street_segments WHERE geometry && {env}"""),
        engine, geom_col="geometry", params=box)
    if segments.empty:
        raise ValueError("No streets are loaded near that point yet. Pick a start inside a "
                         "borough the team has loaded with scripts/load_street_segments.py.")
    segments = split_segment_id(segments)
    in_area = f"segment_id IN (SELECT segment_id FROM street_segments WHERE geometry && {env})"
    # The four point tables don't depend on each other, so ask for them at the same time: a new
    # area loads in about the time of the slowest query instead of the sum (~15 s -> ~6 s).
    # get_engine() keeps up to 3 connections, so at most 3 run at once.
    jobs = {
        "crashes": lambda: pd.read_sql(text(f"""
            SELECT collision_id, segment_id, crash_date, crash_time,
                   number_of_pedestrians_injured, number_of_pedestrians_killed,
                   number_of_cyclist_injured, number_of_cyclist_killed
            FROM crashes WHERE {in_area}"""), engine, params=box),
        "lights": lambda: pd.read_sql(text(f"""
            SELECT unique_key, segment_id, created_date, closed_date, descriptor
            FROM streetlight_complaints WHERE {in_area}"""), engine, params=box),
        "crimes": lambda: _read_crimes(engine, f"WHERE {in_area}", box),
        "tracks": lambda: _read_tracks(engine, f"AND location && {env}", box),
    }
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {name: pool.submit(job) for name, job in jobs.items()}
        found = {name: future.result() for name, future in futures.items()}
    crashes, lights, crimes, tracks = (found[k] for k in ("crashes", "lights", "crimes", "tracks"))
    boroughs = ", ".join(sorted(segments["borough"].dropna().unique()))
    return CityData(segments=segments, crashes=crashes, lights=lights, tracks=tracks, crimes=crimes,
                    source=f"database ({radius_m / 1000:.1f} km around the start, {boroughs})")


def load(refresh: bool = False) -> CityData:
    """Database data for the boroughs in RTB_BOROUGHS, read from the local cache when there is one."""
    boroughs = boroughs_setting()
    slug = "all" if boroughs is None else "-".join(b.lower().replace(" ", "_") for b in boroughs)
    cache = CACHE_DIR / f"rtb_city_{slug}.pkl"
    if cache.exists() and not refresh:
        with cache.open("rb") as f:
            return pickle.load(f)
    city = load_from_db(boroughs=boroughs)
    cache.parent.mkdir(parents=True, exist_ok=True)
    with cache.open("wb") as f:
        pickle.dump(city, f)
    return city


# ---------- Fake data for tests and offline work ----------
def synthetic_city(seed: int = 7) -> CityData:
    """A 12 x 16 grid around BMCC with known dangerous streets, so tests can check the router.

    - "Danger Ave" (column 5) has many pedestrian crashes, mostly in the evening.
    - "Morning St" (row 4) has crashes mostly at 7 to 9 AM.
    - "Dark St" (row 10) has many streetlight complaints but few crashes.
    - "Street 2" (row 2) has many reported violent crimes, mostly late at night.
    - A small park (top-right corner) has footpaths with no cars.
    """
    rng = np.random.default_rng(seed)
    lat0, lon0 = 40.7120, -74.0160
    d_lat, d_lon = 80 / 110_540, 100 / (111_320 * np.cos(np.radians(lat0)))  # ~80 m x 100 m blocks
    rows, cols = 12, 16

    def node(r, c):
        return 1000 + r * 100 + c

    def pos(r, c):
        return lon0 + c * d_lon, lat0 + r * d_lat

    segs = []

    def add(a, b, name, highway, is_street=True):
        u, v = node(*a), node(*b)
        lo, hi = sorted((u, v))
        start, end = (pos(*a), pos(*b)) if u == lo else (pos(*b), pos(*a))
        geom = LineString([start, end])
        length = float(np.hypot((end[0] - start[0]) * 111_320 * np.cos(np.radians(lat0)),
                                (end[1] - start[1]) * 110_540))
        segs.append({"segment_id": f"{lo}-{hi}-0", "u": lo, "v": hi, "key": 0,
                     "borough": "Manhattan", "name": name, "highway": highway,
                     "length_m": round(length, 1), "is_street": is_street, "geometry": geom})

    park = lambda r, c: r >= 8 and c >= 12  # noqa: E731
    for r in range(rows):
        for c in range(cols):
            if c + 1 < cols:  # east-west streets
                if park(r, c) and park(r, c + 1):
                    add((r, c), (r, c + 1), "Park Path", "footway", is_street=False)
                else:
                    name = {4: "Morning St", 10: "Dark St"}.get(r, f"Street {r}")
                    add((r, c), (r, c + 1), name, "residential")
            if r + 1 < rows:  # north-south avenues
                if park(r, c) and park(r + 1, c):
                    add((r, c), (r + 1, c), "Park Path", "footway", is_street=False)
                else:
                    name = "Danger Ave" if c == 5 else f"Avenue {c}"
                    add((r, c), (r + 1, c), name, "primary" if c in (5, 9) else "secondary")
    segments = gpd.GeoDataFrame(segs, geometry="geometry", crs=4326)

    crashes, today = [], pd.Timestamp("2026-11-30")
    for seg in segments.itertuples():
        if not seg.is_street:
            continue
        n, hour_center, ped_rate = rng.poisson(0.4), rng.uniform(0, 24), 0.15
        if seg.name == "Danger Ave":
            n, hour_center, ped_rate = rng.poisson(6), 20.5, 0.6
        elif seg.name == "Morning St":
            n, hour_center, ped_rate = rng.poisson(4), 8.0, 0.5
        for _ in range(n):
            hour = (rng.normal(hour_center, 1.5)) % 24
            crashes.append({
                "collision_id": f"c{len(crashes)}", "segment_id": seg.segment_id,
                "crash_date": (today - pd.Timedelta(days=int(rng.integers(0, 730)))).date(),
                "crash_time": f"{int(hour):02d}:{int(hour % 1 * 60):02d}:00",
                "number_of_pedestrians_injured": int(rng.random() < ped_rate),
                "number_of_pedestrians_killed": int(rng.random() < ped_rate * 0.02),
                "number_of_cyclist_injured": int(rng.random() < 0.1),
                "number_of_cyclist_killed": 0,
            })
    lights = []
    for seg in segments.itertuples():
        n = rng.poisson(5) if seg.name == "Dark St" else rng.poisson(0.15)
        for _ in range(n if seg.is_street else 0):
            lights.append({"unique_key": f"l{len(lights)}", "segment_id": seg.segment_id,
                           "created_date": today - pd.Timedelta(days=int(rng.integers(0, 730))),
                           "closed_date": pd.NaT, "descriptor": "Street Light Out"})
    crimes = []
    for seg in segments.itertuples():
        if not seg.is_street:
            continue
        n = rng.poisson(6) if seg.name == "Street 2" else rng.poisson(0.2)
        for _ in range(n):
            hour = rng.normal(23.0, 1.5) % 24
            crimes.append({"segment_id": seg.segment_id,
                           "complaint_date": (today - pd.Timedelta(days=int(rng.integers(0, 730)))).date(),
                           "complaint_time": f"{int(hour):02d}:{int(hour % 1 * 60):02d}:00",
                           "offense": "ROBBERY" if rng.random() < 0.5 else "FELONY ASSAULT"})
    park_lon, park_lat = pos(10, 14)
    tracks = pd.DataFrame([{"name": "Test Park Track", "lat": park_lat, "lon": park_lon}])
    return CityData(segments=segments, crashes=pd.DataFrame(crashes),
                    lights=pd.DataFrame(lights), source="synthetic", tracks=tracks,
                    crimes=pd.DataFrame(crimes))
