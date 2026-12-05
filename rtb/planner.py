"""One call for the app: request in, route + plain route + facts + explanation out.

Data comes in one of two ways:
  - Area mode (default): for each request, load only the streets within a few km of the start
    (build guide Step 17), cached so the same area loads once. Works anywhere in NYC.
  - Preloaded: prepare(city) with a CityData (tests, offline demo), or RTB_BOROUGHS set in .env
    to preload whole boroughs at startup.
"""

from __future__ import annotations

import math
import os
import pickle
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from rtb import ai
from rtb.data import CACHE_DIR, CityData, load, load_area, load_from_db
from rtb.risk import CRIME_SEVERITY, MODES, RiskModel, crime_weight, park_bonus
from rtb.router import (Route, StreetGraph, alternative_paths, distinct_alternatives, plan_loop,
                        safest_path)
from rtb.sun import NYC_TZ, is_dark

MAX_START_DISTANCE_M = 300   # a start point farther than this from any loaded street is refused
# A to B (an end address instead of a loop): the end must be at least this far from the start
# (closer, a loop makes more sense), and at most a 13 km run away, the longest loop the app
# plans: 13 km of streets is about 10 km in a straight line (GRID_DETOUR, rtb/router.py).
MIN_END_DISTANCE_M = 150
MAX_END_STRAIGHT_M = 10_000
HIGH_RISK = 2.0              # "risky street" = at least twice the average block
RUN_MIN_PER_KM = 6           # build guide Step 19
TRACK_NEAR_M = 150           # a running track this close to the route counts as "passed"
MODEL_SCORES = Path(".cache/rtb_model_scores.pkl")  # written by scripts/train_risk_model.py
AREA_CACHE_SIZE = 6
# RTB_PRELOAD_BOROUGHS="Manhattan,Brooklyn" loads whole boroughs when the API starts, so every
# start in them plans in about a second instead of waiting 10 to 30 s for its area to load.
# Memory: Manhattan about 0.6 GB, Manhattan + Brooklyn about 1.4 GB (measured Dec 4), so only
# turn it on where the host allows that much RAM per service. Off by default.
PRELOAD_ENV = "RTB_PRELOAD_BOROUGHS"
PRELOAD_AREA_CACHE_SIZE = 2  # with boroughs in memory, keep fewer extra areas
BOROUGH_CACHE_MAX_AGE_S = 6 * 3600  # a borough's pickled data is reused for this long
# Loaded in the background when the API starts, so the first route from these common starts
# (the app's default, the example in its text box, a likely demo) doesn't wait for the database.
WARM_STARTS = ("BMCC", "Washington Square Park", "Times Square")
WARM_KM = 5.0                # the app's default distance (each distance band is its own area)

_state: dict = {}            # preloaded data (tests, offline, RTB_BOROUGHS)
_areas: "OrderedDict[tuple, dict]" = OrderedDict()
_areas_lock = threading.Lock()  # requests and the warm-up share the cache
_boroughs: dict[str, dict] = {}  # borough name -> its own preloaded context (preload_boroughs)


def _model_scores():
    if MODEL_SCORES.exists():
        with MODEL_SCORES.open("rb") as f:
            return pickle.load(f)
    return None


def _build(city: CityData) -> dict:
    graph = StreetGraph(city)
    center = graph.xy.mean(axis=0)
    return {"city": city, "model": RiskModel(segment_prior=_model_scores()).fit(city),
            "graph": graph, "data_center": center,
            "data_radius_m": float(np.sqrt(((graph.xy - center) ** 2).sum(axis=1)).max())}


def prepare(city: CityData | None = None) -> dict:
    """Preload data once (Streamlit: call at startup). Without a city and without RTB_BOROUGHS
    in .env, nothing is preloaded and each request loads its own area."""
    if city is not None:
        _state.clear()
        _state.update(_build(city))
    elif "graph" not in _state and os.getenv("RTB_BOROUGHS"):
        _state.update(_build(load()))
    return _state


def area_radius_m(target_m: float) -> float:
    return max(2500.0, 0.5 * target_m + 1000.0)


def preload_setting() -> list[str]:
    return [b.strip() for b in os.getenv(PRELOAD_ENV, "").split(",") if b.strip()]


def _load_borough(name: str) -> CityData:
    """One borough from the database, or from a pickle written in the last few hours (so a
    restart of the same deploy doesn't reload it)."""
    cache = CACHE_DIR / f"rtb_borough_{name.lower().replace(' ', '_')}.pkl"
    if cache.exists() and time.time() - cache.stat().st_mtime < BOROUGH_CACHE_MAX_AGE_S:
        with cache.open("rb") as f:
            return pickle.load(f)
    city = load_from_db(boroughs=[name])
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("wb") as f:
            pickle.dump(city, f)
    except OSError as error:  # a read-only or full disk only costs the next restart its speed
        print(f"[rtb.planner] couldn't cache {name}: {error}")
    return city


def preload_boroughs(names: list[str] | None = None) -> None:
    """Load whole boroughs, one at a time (run in a background thread when the API starts).
    Each borough gets its own street graph: the loaded streets don't join across the rivers,
    and a graph routes only on its biggest connected piece, so one graph for Manhattan and
    Brooklyn together would drop Manhattan. Until a borough is ready, its starts load their
    area as before."""
    for name in names if names is not None else preload_setting():
        try:
            started = time.monotonic()
            city = _load_borough(name)
            if city.segments.empty:
                print(f"[rtb.planner] preload: no streets loaded for {name}, skipping it")
                continue
            built = _build(city)
            with _areas_lock:
                _boroughs[name] = built
                while len(_areas) > PRELOAD_AREA_CACHE_SIZE:  # boroughs now cover most starts
                    _areas.popitem(last=False)
            print(f"[rtb.planner] preloaded {name}: {len(city.segments):,} street segments "
                  f"in {time.monotonic() - started:.0f} s")
        except Exception as error:  # that borough just keeps loading area by area
            print(f"[rtb.planner] preload skipped {name}: {type(error).__name__}: {error}")


def _borough_for(lat: float, lon: float) -> dict | None:
    """The preloaded borough whose streets are nearest the start, if any is within reach."""
    with _areas_lock:
        boroughs = list(_boroughs.values())
    best, best_m = None, MAX_START_DISTANCE_M
    for ctx in boroughs:
        meters = ctx["graph"].distance_to_network_m(lat, lon)
        if meters <= best_m:
            best, best_m = ctx, meters
    return best


def _context(lat: float, lon: float, target_m: float) -> dict:
    if "graph" in _state:
        return _state
    borough = _borough_for(lat, lon)
    if borough is not None:
        return borough
    return _area_context(lat, lon, target_m)


def straight_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line meters between two (lat, lon) points (fine at NYC's scale)."""
    dy = (a[0] - b[0]) * 110_540
    dx = (a[1] - b[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
    return float(math.hypot(dx, dy))


def _pair_context(start: tuple[float, float], end: tuple[float, float]) -> dict:
    """Streets for a route from start to end: a preloaded borough that has both, else the area
    around the midpoint, big enough to hold both with room for a detour."""
    if "graph" in _state:
        return _state
    with _areas_lock:
        boroughs = list(_boroughs.values())
    for ctx in boroughs:
        g = ctx["graph"]
        if max(g.distance_to_network_m(*start), g.distance_to_network_m(*end)) <= MAX_START_DISTANCE_M:
            return ctx
    mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
    # area_radius_m(target) = 0.5 x target + 1 km: half the distance plus 1.5 km of margin.
    return _area_context(mid[0], mid[1], straight_m(start, end) + 1000)


def _area_context(lat: float, lon: float, target_m: float) -> dict:
    radius = area_radius_m(target_m)
    key = (round(lat / 0.005), round(lon / 0.005), round(radius / 500))
    with _areas_lock:
        if key in _areas:
            _areas.move_to_end(key)
            return _areas[key]
    city = load_area(lat, lon, radius)
    if not city.segments.empty and city.crashes.empty:
        # Streets but zero crashes in a few km of NYC means the database hid them, usually
        # row-level security without a policy for this login. Don't plan on fake zeros.
        raise ValueError("The database returned streets but no crashes for this area, so "
                         "the planner can't score risk. Check that its login is allowed to "
                         "read the crashes table (row-level security policy).")
    built = _build(city)
    with _areas_lock:
        _areas[key] = built
        _areas.move_to_end(key)
        while len(_areas) > (PRELOAD_AREA_CACHE_SIZE if _boroughs else AREA_CACHE_SIZE):
            _areas.popitem(last=False)
    return built


def warm_up(starts=WARM_STARTS, km: float = WARM_KM) -> None:
    """Load the areas around common starts, one at a time (run in a background thread)."""
    for place in starts:
        try:
            _, lat, lon = ai._start_point(place, [], use_geocoder=True)
            _context(lat, lon, km * 1000)
            print(f"[rtb.planner] ready: {place}")
        except Exception as error:  # a slow or missing area just loads on first use instead
            print(f"[rtb.planner] warm-up skipped {place}: {type(error).__name__}: {error}")


def _period(months: int) -> str:
    if months >= 18:
        return f"past {round(months / 12)} years"
    return "past year" if months >= 11 else f"past {months} months"


def _route_json(route: Route) -> dict:
    features = [{"type": "Feature",
                 "properties": {"segment_id": sid, "risk": round(r, 2)},
                 "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in pts]}}
                for sid, r, pts in zip(route.segment_ids, route.risk_by_segment, route.segment_coords)]
    return {"km": round(route.length_m / 1000, 2), "miles": round(route.miles, 2),
            "length_m": round(route.length_m), "mean_risk": round(route.mean_risk, 2),
            "streets": route.streets, "segment_ids": route.segment_ids,
            "coords": [list(c) for c in route.coords],
            "geojson": {"type": "FeatureCollection", "features": features}}


def _tracks_near(route: Route, tracks, within_m: float = TRACK_NEAR_M) -> list[str]:
    if tracks is None or tracks.empty:
        return []
    pts = np.array(route.coords[:: max(1, len(route.coords) // 400)])
    lat0 = math.radians(pts[:, 0].mean())
    names = []
    for t in tracks.itertuples():
        dy = (pts[:, 0] - t.lat) * 110_540
        dx = (pts[:, 1] - t.lon) * 111_320 * math.cos(lat0)
        if np.sqrt(dx ** 2 + dy ** 2).min() <= within_m and isinstance(t.name, str):
            names.append(t.name)
    return sorted(set(names))


def readable_streets(names, limit: int) -> list[str]:
    """Street names a person can read, each once, in order. OpenStreetMap joins a block's
    several names with ";" and "/" ("Schwartz Plaza / Washington Square East; Washington
    Square East"), so split those, and drop paths and unnamed blocks."""
    out: list[str] = []
    for name in names:
        if not isinstance(name, str):
            continue
        for part in re.split(r"\s*[;/]\s*", name):
            part = part.strip()
            if part and part.lower() not in ("path", "unnamed street") and part not in out:
                out.append(part)
    return out[:limit]


def route_summary(route: Route, plain: Route, ctx: dict, *, start_name: str, when: datetime,
                  mode: str, hour: float) -> dict:
    """Step 19: only real facts about the route, for the app panel and the AI explanation."""
    model: RiskModel = ctx["model"]
    names = model.segments["name"]
    safe_ids = set(route.segment_ids)
    avoided: dict[str, float] = {}
    for sid, r in zip(plain.segment_ids, plain.risk_by_segment):
        name = names.get(sid)
        if sid not in safe_ids and r >= HIGH_RISK and isinstance(name, str):
            avoided[name] = max(avoided.get(name, 0), r)
    on_route = set(readable_streets(route.streets, len(route.streets) * 3))
    avoided_names = [n for n in readable_streets(
        [n for n, _ in sorted(avoided.items(), key=lambda kv: -kv[1])], 50) if n not in on_route][:3]
    lengths = model.segments["length_m"]
    park_m = sum(lengths.get(sid, 0) for sid in route.segment_ids if model.carfree.get(sid, False))
    reduction = max(0.0, 1 - route.mean_risk / plain.mean_risk) if plain.mean_risk else 0.0
    km = route.length_m / 1000
    crime_counted = bool(getattr(model, "has_crime", False) and crime_weight(mode))
    sources = "police-reported crashes and 311 streetlight complaints"
    if crime_counted:
        sources = "police-reported crashes, 311 streetlight complaints and NYPD violent-crime reports"
    facts = {
        "start": start_name,
        "time": when.strftime("%-I:%M %p, %a %b %-d"),
        "mode": mode,
        "dark": mode == "dark",
        "route_km": round(km, 1),
        "route_miles": round(route.miles, 1),
        "minutes_at_6_min_per_km": round(km * RUN_MIN_PER_KM),
        "main_streets": readable_streets(route.streets, 6),
        "park_and_greenway_km": round(park_m / 1000, 1),
        "running_tracks_passed": _tracks_near(route, ctx["city"].tracks),
        # The drop in the route's average risk score (crashes + streetlights + crime, per
        # block). Not a crash count: injury_crashes_passed says that.
        "risk_score_reduction_pct": round(reduction * 100),
        "injury_crashes_passed": _injury_crashes(model, route),
        "plain_route_injury_crashes_passed": _injury_crashes(model, plain),
        "crash_hotspots_passed": len(safe_ids & model.hotspots),
        "plain_route_crash_hotspots_passed": len(set(plain.segment_ids) & model.hotspots),
        "crash_hotspots_avoided": len(set(plain.segment_ids) & model.hotspots - safe_ids),
        "avoided_streets": avoided_names,
        "route_people_hurt_near_this_hour": model.hurt_near_hour(route.segment_ids, hour),
        "plain_route_people_hurt_near_this_hour": model.hurt_near_hour(plain.segment_ids, hour),
        "history_period": _period(model.history_months),
        "data_note": f"Based on {sources} from the {_period(model.history_months)}.",
        "crime_counted": crime_counted,
    }
    if crime_counted:  # only when crime shaped the route, so the AI never mentions it otherwise
        facts["route_violent_crime_reports"] = _reports(model, route)
        facts["plain_route_violent_crime_reports"] = _reports(model, plain)
    return facts


def _injury_crashes(model: RiskModel, route: Route) -> int:
    """Crashes that hurt someone on foot or on a bike, on the streets of this route, each street
    counted once (the same count as the app's crashes_passed, _app_route)."""
    streets = {model.parent_street.get(sid, sid) for sid in route.segment_ids}
    return int(model.injury_crashes.reindex(list(streets)).fillna(0).sum())


def _reports(model: RiskModel, route: Route) -> int:
    """Violent-crime reports on the streets of this route, each street counted once."""
    streets = {model.parent_street.get(sid, sid) for sid in route.segment_ids}
    return int(model.crime_reports.reindex(list(streets)).fillna(0).sum())


def plan(text: str | None = None, *, start: tuple[float, float] | None = None,
         km: float | None = None, miles: float | None = None, when: datetime | None = None,
         mode: str | None = None, avoid_busy: bool | None = None, prefer_parks: bool | None = None,
         city: CityData | None = None, use_llm: bool = True, _keep: bool = False,
         start_name: str | None = None, end: tuple[float, float] | None = None,
         end_name: str | None = None) -> dict:
    """Plan a lower-risk loop, or with `end` (lat, lon) a lower-risk route from start to end.

    text:  what the runner typed, e.g. "5k loop from Washington Square Park tonight".
    start, km/miles, when, mode ("day" / "dark" / "heat"), avoid_busy, prefer_parks:
           values set in the app (map click, distance buttons, time slider) override the text.
    """
    if city is not None:
        prepare(city)
    req = ai.parse_request(text or "", use_llm=use_llm and bool(text))
    if start is not None:
        req.lat, req.lon, req.start_name = start[0], start[1], start_name or "the point you picked"
    if km is not None:
        req.miles = float(km) / 1.609344
    if miles is not None:
        req.miles = float(miles)
    if when is not None:
        req.when = when if when.tzinfo else when.replace(tzinfo=NYC_TZ)
        req.dark = is_dark(req.when)
    if avoid_busy is not None:
        req.avoid_busy = avoid_busy
    if prefer_parks is not None:
        req.prefer_parks = prefer_parks
    mode = mode or ("dark" if req.dark else "day")

    warnings = list(req.notes)
    hour = req.when.hour + req.when.minute / 60
    start = (req.lat, req.lon)
    if end is not None:  # A to B: the two places set the length
        apart = straight_m(start, end)
        if apart < MIN_END_DISTANCE_M:
            raise ValueError("The end is right next to the start. Press Loop for a loop instead, "
                             "or pick an end farther away.")
        if apart > MAX_END_STRAIGHT_M:
            raise ValueError(f"The end is {apart / 1000:.0f} km from the start in a straight line, "
                             "more than a 13 km run. Pick an end closer to the start.")
        ctx = _pair_context(start, end)
        graph: StreetGraph = ctx["graph"]
        # The graph keeps only its biggest connected piece: across water the loaded streets
        # may not join, and the far side is left out.
        if max(graph.distance_to_network_m(*start), graph.distance_to_network_m(*end)) > MAX_START_DISTANCE_M:
            raise ValueError("Couldn't connect the start and the end on the streets loaded, "
                             "maybe because there is water between them. Try an end on the same "
                             "side of the river.")
        risk = ctx["model"].risk(hour, mode=mode, prefer_parks=req.prefer_parks)
        safe = safest_path(graph, start, end, risk, safety=req.safety)
        plain = safest_path(graph, start, end, risk, safety=0.0)
        target_m = safe.length_m
        parent = ctx["model"].parent_street
        find_alternatives = lambda: alternative_paths(  # noqa: E731
            graph, start, end, risk, safe, safety=req.safety, same_block=lambda sid: parent.get(sid, sid))
    else:
        target_m = req.miles * 1609.344
        ctx = _context(req.lat, req.lon, target_m)
        graph = ctx["graph"]
        if graph.distance_to_network_m(req.lat, req.lon) > MAX_START_DISTANCE_M:
            raise ValueError("That start point is more than 300 m from any loaded street. "
                             "Pick a point on a street in a borough the team has loaded.")
        sx, sy = graph.to_xy(req.lat, req.lon)
        if np.hypot(*(np.array([sx, sy]) - ctx["data_center"])) + target_m / (3 * 1.27) > ctx["data_radius_m"]:
            warnings.append("This loop reaches the edge of the loaded streets, so it may be shorter "
                            "or squarer than asked.")
        risk = ctx["model"].risk(hour, mode=mode, prefer_parks=req.prefer_parks)
        safe, tried = plan_loop(graph, req.lat, req.lon, target_m, risk, safety=req.safety)
        plain, _ = plan_loop(graph, req.lat, req.lon, target_m, risk, safety=0.0)
        for label, r in (("loop", safe), ("comparison loop", plain)):
            off = r.length_m / target_m - 1
            if abs(off) > 0.10:
                warnings.append(f"The {label} is {r.length_m / 1000:.1f} km, {abs(off):.0%} "
                                f"{'shorter' if off < 0 else 'longer'} than asked: the streets here "
                                "don't allow a closer fit.")
        parent = ctx["model"].parent_street
        # Other loops worth offering: lower risk first, each mostly on different streets.
        find_alternatives = lambda: distinct_alternatives(  # noqa: E731
            safe, tried, target_m, same_block=lambda sid: parent.get(sid, sid))
    facts = route_summary(safe, plain, ctx, start_name=req.start_name, when=req.when,
                          mode=mode, hour=hour)
    if end is not None:
        facts["end"] = end_name or "the point you picked"
    explanation, explained_by = ai.explain_route(facts, req.text, use_llm=use_llm)

    result = {
        "request": {"text": req.text, "start_name": req.start_name, "start": [req.lat, req.lon],
                    "end_name": facts.get("end"), "end": list(end) if end is not None else None,
                    "km": round(target_m / 1000, 2), "miles": round(target_m / 1609.344, 2),
                    "when": req.when.isoformat(), "mode": mode, "dark": req.dark,
                    "avoid_busy": req.avoid_busy, "prefer_parks": req.prefer_parks,
                    "parsed_by": req.parsed_by},
        "route": _route_json(safe),
        "plain_route": _route_json(plain),
        "facts": facts,
        "explanation": explanation,
        "explained_by": explained_by,
        "warnings": warnings,
        "data_source": ctx["city"].source,
    }
    if _keep:  # plan_for_app needs the routes themselves, not just their JSON
        result["_internal"] = (safe, plain, ctx, int(round(hour)) % 24, risk)
        result["_alternatives"] = find_alternatives()
    return result


# ---------- The app's /plan contract (frontend/README.md, "The /plan API") ----------
# The app page POSTs {text, start: {address}, distance_km, mode, preferences} and expects
# route / shortest / comparison in the shape below. Layer values follow guide Step 12: each
# layer scaled from 0 (fewest reported problems) to 1 (most), per meter of street, ranked
# against the streets loaded around the start.

APP_MODES = {"day": "day", "night": "dark", "dark": "dark", "heat": "heat"}
MODE_HOURS = {"day": 12, "dark": 21, "heat": 15}  # used when the clock disagrees with the mode


def _length_weighted_rank(values: pd.Series, lengths: pd.Series) -> pd.Series:
    """0..1: share of street length (in the loaded area) with a lower value. Ties share a rank."""
    order = values.sort_values(kind="mergesort")
    w = lengths.reindex(order.index).fillna(0).to_numpy(dtype=float)
    total = w.sum() or 1.0
    cum = np.cumsum(w) - w / 2
    ranks = pd.Series(cum / total, index=order.index)
    return ranks.groupby(order).transform("mean").reindex(values.index)


def _app_route(route: Route, ctx: dict, ranks: dict, hour: int, counted: list[str]) -> dict:
    model: RiskModel = ctx["model"]
    lengths = model.segments["length_m"].reindex(route.segment_ids).fillna(0).to_numpy(dtype=float)
    total_len = lengths.sum() or 1.0

    def mean_rank(name: str) -> float:
        return float(np.dot(ranks[name].reindex(route.segment_ids).fillna(0).to_numpy(), lengths) / total_len)

    # Count each street's reported points once, even if the loop uses it twice or runs on its
    # sidewalk (sidewalks share their street's crashes and complaints).
    streets = {model.parent_street.get(sid, sid) for sid in route.segment_ids}
    crashes = int(model.injury_crashes.reindex(list(streets)).fillna(0).sum())
    lights = int(model.light_complaints.reindex(list(streets)).fillna(0).sum())
    crime = None
    if "crime" in ranks:  # only where crime data is loaded
        crime = {"value": round(mean_rank("crime"), 2), "count": _reports(model, route)}
    km = route.length_m / 1000
    return {
        "coordinates": [[round(lat, 6), round(lon, 6)] for lat, lon in route.coords],
        "length_m": round(route.length_m),
        "minutes": round(km * RUN_MIN_PER_KM),
        "risk": {
            "score": round(100 * mean_rank("total")),
            "layers": {
                "crash": {"value": round(mean_rank("crash"), 2), "count": crashes},
                "lighting": {"value": round(mean_rank("lighting"), 2), "count": lights},
                "crime": crime,
                "heat": None,
            },
            "counted": counted,  # the layers that shaped this route in this mode
        },
        "crashes_passed": crashes,
        "streetlight_complaints_passed": lights,
        "main_streets": readable_streets(route.streets, 6),
    }


def compare_routes(result: dict, *, alternatives: bool = False) -> tuple:
    """Our loop and the plain shortest loop in the app's shape (counts, layer values, weights),
    from plan(..., _keep=True). Used by plan_for_app and the MCP server (rtb/mcp_server.py).
    With alternatives=True, also the other loops on offer in the same shape (a third item)."""
    route, plain, ctx, hour, risk = result.pop("_internal")
    other_routes = result.pop("_alternatives", []) if alternatives else []
    result.pop("_alternatives", None)  # Route objects: never left in a result sent as JSON

    model: RiskModel = ctx["model"]
    lengths = model.segments["length_m"]
    ranks = {"crash": _length_weighted_rank(model.crash_index[hour], lengths),
             "lighting": _length_weighted_rank(model.light_index, lengths),
             "total": _length_weighted_rank(risk, lengths)}
    if getattr(model, "has_crime", False):
        ranks["crime"] = _length_weighted_rank(model.crime_index[hour], lengths)
    req = result["request"]
    weights = MODES[req["mode"]]
    counted = [name for name in ("crash", "lighting") if weights[name] > 0]
    if "crime" in ranks and crime_weight(req["mode"]) > 0:
        counted.append("crime")
    ours = _app_route(route, ctx, ranks, hour, counted)
    short = _app_route(plain, ctx, ranks, hour, counted)
    others = [_app_route(r, ctx, ranks, hour, counted) for r in other_routes]
    # The weights this plan actually used, so the page can show how the route was weighted
    # (risk.py: risk = crash x crash index + lighting x light index + crime x crime index,
    # plus the park bonus on car-free paths). crime is None where no crime data is loaded.
    weighting = {
        "weights": {
            "crash": weights["crash"],
            "lighting": weights["lighting"],
            "crime": crime_weight(req["mode"]) if "crime" in ranks else None,
            "park_bonus": park_bonus(req["mode"], req["prefer_parks"]),
        },
        "crime_severity": dict(CRIME_SEVERITY) if "crime" in ranks else None,
    }
    for r in (ours, short, *others):
        r["risk"].update(weighting)
    return (ours, short, others) if alternatives else (ours, short)


def plan_for_app(body: dict, *, use_llm: bool = True, now: datetime | None = None) -> dict:
    """POST /plan for the app page. Text, when given, wins over the form fields (README)."""
    text = (body.get("text") or "").strip() or None
    prefs = body.get("preferences") or {}
    address = ((body.get("start") or {}).get("address") or "").strip()
    mode = APP_MODES.get(str(body.get("mode") or "day").lower())
    if mode is None:
        raise ValueError('mode must be "day", "night" or "heat".')
    now = (now or datetime.now(NYC_TZ)).astimezone(NYC_TZ)

    # Which fields the text sets itself; the form fills in the rest.
    said = ai._rules_parse(text) if text else {}
    notes: list[str] = []
    kwargs: dict = {}
    if not said.get("start_place"):
        name, lat, lon = ai._start_point(address or None, notes, use_geocoder=bool(address),
                                         use_llm=use_llm)
        kwargs["start"] = (lat, lon)
    # An end address makes it a route from start to end: the two places set the length, so
    # distance_km (form or text) is not used.
    # Loop or A to B. Words that name an end ("from A to B", "end at B") win; words that ask
    # for a loop get one; otherwise the end box decides, like every other field the text
    # leaves out. So plain English alone plans a loop, and an end typed in the end box isn't
    # lost to old text left in the "Ask in plain English" box.
    form_end = ((body.get("end") or {}).get("address") or "").strip()
    if text and said.get("end_place"):
        end_address = said["end_place"]
    elif text and re.search(r"\b(loop|loops|round trip|vuelta|circuito)\b", text, re.I):
        end_address = ""
    else:
        end_address = form_end
    if end_address:
        kwargs["end_name"], *end_point = ai._end_point(end_address, use_llm=use_llm)
        kwargs["end"] = tuple(end_point)
    elif not said.get("distance_km"):
        try:
            kwargs["km"] = float(body.get("distance_km") or 5)
        except (TypeError, ValueError):
            raise ValueError("distance_km must be a number, like 5.")
    if not said.get("time_24h"):
        # Plans are per hour: the time slider sends an hour, else now rounded to the nearest
        # hour (9:57 PM plans for 10 PM, like the slider shows).
        hour = body.get("hour")
        if hour is not None:
            if not (isinstance(hour, int) and 0 <= hour <= 23):
                raise ValueError("hour must be a whole hour from 0 to 23.")
            when = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if mode != "heat":  # the slider's hour decides day or after dark, by real sunset
                mode = "dark" if is_dark(when) else "day"
        else:
            when = (now + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
            if (mode == "dark") != is_dark(when):  # e.g. "After dark" pressed at noon
                when = when.replace(hour=MODE_HOURS[mode])
        kwargs["when"], kwargs["mode"] = when, mode
    if not said.get("prefer_parks"):
        kwargs["prefer_parks"] = bool(prefs.get("prefer_parks"))
    if not said.get("avoid_busy_roads"):
        kwargs["avoid_busy"] = bool(prefs.get("avoid_busy_roads"))

    if "start" in kwargs:
        kwargs["start_name"] = name
    result = plan(text, use_llm=use_llm, _keep=True, **kwargs)
    ours, short, others = compare_routes(result, alternatives=True)
    req = result["request"]
    end_at_track = bool(prefs.get("end_at_track")) or bool(said.get("end_at_track"))
    warnings = notes + result["warnings"]
    if end_at_track and not req["end"] and not any("track" in w.lower() for w in warnings):
        warnings.append("Ending at a running track isn't supported yet, so this is a loop.")
    return {
        "request": {
            "text": text,
            "start": {"address": req["start_name"], "lat": req["start"][0], "lng": req["start"][1]},
            # null for a loop; for A to B the end, and distance_km is then the route's length.
            "end": ({"address": req["end_name"], "lat": req["end"][0], "lng": req["end"][1]}
                    if req["end"] else None),
            "distance_km": req["km"],
            "mode": "night" if req["mode"] == "dark" else req["mode"],
            "time": req["when"],
            "preferences": {"avoid_busy_roads": req["avoid_busy"],
                            "prefer_parks": req["prefer_parks"], "end_at_track": end_at_track},
        },
        "route": ours,
        "shortest": short,
        # Up to 2 more loops (or A-to-B routes), same shape as route, each sharing at most half
        # its blocks with route and with each other (router.distinct_alternatives, or
        # router.alternative_paths for A to B). [] when none qualify.
        "alternatives": others,
        "comparison": {
            "crashes_avoided": max(0, short["crashes_passed"] - ours["crashes_passed"]),
            "extra_m": ours["length_m"] - short["length_m"],
            "score_difference": short["risk"]["score"] - ours["risk"]["score"],
        },
        "explanation": result["explanation"],
        "warnings": warnings,
    }
