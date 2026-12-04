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
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np

from rtb import ai
from rtb.data import CityData, load, load_area
from rtb.risk import RiskModel
from rtb.router import Route, StreetGraph, plan_loop
from rtb.sun import NYC_TZ, is_dark

MAX_START_DISTANCE_M = 300   # a start point farther than this from any loaded street is refused
HIGH_RISK = 2.0              # "risky street" = at least twice the average block
RUN_MIN_PER_KM = 6           # build guide Step 19
TRACK_NEAR_M = 150           # a running track this close to the route counts as "passed"
MODEL_SCORES = Path(".cache/rtb_model_scores.pkl")  # written by scripts/train_risk_model.py
AREA_CACHE_SIZE = 6

_state: dict = {}            # preloaded data (tests, offline, RTB_BOROUGHS)
_areas: "OrderedDict[tuple, dict]" = OrderedDict()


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


def _context(lat: float, lon: float, target_m: float) -> dict:
    if "graph" in _state:
        return _state
    radius = area_radius_m(target_m)
    key = (round(lat / 0.005), round(lon / 0.005), round(radius / 500))
    if key not in _areas:
        _areas[key] = _build(load_area(lat, lon, radius))
        while len(_areas) > AREA_CACHE_SIZE:
            _areas.popitem(last=False)
    _areas.move_to_end(key)
    return _areas[key]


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
    avoided_names = [n for n, _ in sorted(avoided.items(), key=lambda kv: -kv[1])
                     if n not in set(route.streets)][:3]
    lengths = model.segments["length_m"]
    park_m = sum(lengths.get(sid, 0) for sid in route.segment_ids if model.carfree.get(sid, False))
    reduction = max(0.0, 1 - route.mean_risk / plain.mean_risk) if plain.mean_risk else 0.0
    km = route.length_m / 1000
    return {
        "start": start_name,
        "time": when.strftime("%-I:%M %p, %a %b %-d"),
        "mode": mode,
        "dark": mode == "dark",
        "route_km": round(km, 1),
        "route_miles": round(route.miles, 1),
        "minutes_at_6_min_per_km": round(km * RUN_MIN_PER_KM),
        "main_streets": [s for s in route.streets if s not in ("path", "unnamed street")][:6],
        "park_and_greenway_km": round(park_m / 1000, 1),
        "running_tracks_passed": _tracks_near(route, ctx["city"].tracks),
        "risk_reduction_pct": round(reduction * 100),
        "crash_hotspots_passed": len(safe_ids & model.hotspots),
        "plain_route_crash_hotspots_passed": len(set(plain.segment_ids) & model.hotspots),
        "crash_hotspots_avoided": len(set(plain.segment_ids) & model.hotspots - safe_ids),
        "avoided_streets": avoided_names,
        "route_people_hurt_near_this_hour": model.hurt_near_hour(route.segment_ids, hour),
        "plain_route_people_hurt_near_this_hour": model.hurt_near_hour(plain.segment_ids, hour),
        "history_period": _period(model.history_months),
        "data_note": (f"Based on police-reported crashes and 311 streetlight complaints from the "
                      f"{_period(model.history_months)}."),
    }


def plan(text: str | None = None, *, start: tuple[float, float] | None = None,
         km: float | None = None, miles: float | None = None, when: datetime | None = None,
         mode: str | None = None, avoid_busy: bool | None = None, prefer_parks: bool | None = None,
         city: CityData | None = None, use_llm: bool = True) -> dict:
    """Plan a lower-risk loop.

    text:  what the runner typed, e.g. "5k loop from Washington Square Park tonight".
    start, km/miles, when, mode ("day" / "dark" / "heat"), avoid_busy, prefer_parks:
           values set in the app (map click, distance buttons, mode buttons) override the text.
    """
    if city is not None:
        prepare(city)
    req = ai.parse_request(text or "", use_llm=use_llm and bool(text))
    if start is not None:
        req.lat, req.lon, req.start_name = start[0], start[1], "the point you picked"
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

    target_m = req.miles * 1609.344
    ctx = _context(req.lat, req.lon, target_m)
    graph: StreetGraph = ctx["graph"]
    warnings = list(req.notes)
    if graph.distance_to_network_m(req.lat, req.lon) > MAX_START_DISTANCE_M:
        raise ValueError("That start point is more than 300 m from any loaded street. "
                         "Pick a point on a street in a borough the team has loaded.")
    sx, sy = graph.to_xy(req.lat, req.lon)
    if np.hypot(*(np.array([sx, sy]) - ctx["data_center"])) + target_m / (3 * 1.27) > ctx["data_radius_m"]:
        warnings.append("This loop reaches the edge of the loaded streets, so it may be shorter "
                        "or squarer than asked.")

    hour = req.when.hour + req.when.minute / 60
    risk = ctx["model"].risk(hour, mode=mode, prefer_parks=req.prefer_parks)
    safe, _ = plan_loop(graph, req.lat, req.lon, target_m, risk, safety=req.safety)
    plain, _ = plan_loop(graph, req.lat, req.lon, target_m, risk, safety=0.0)
    facts = route_summary(safe, plain, ctx, start_name=req.start_name, when=req.when,
                          mode=mode, hour=hour)
    explanation, explained_by = ai.explain_route(facts, req.text, use_llm=use_llm)

    return {
        "request": {"text": req.text, "start_name": req.start_name, "start": [req.lat, req.lon],
                    "km": round(req.miles * 1.609344, 2), "miles": round(req.miles, 2),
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
