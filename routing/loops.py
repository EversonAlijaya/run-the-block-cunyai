"""Build guide Steps 18 and 19: loops and route facts.

    from routing.loops import make_loop, route_summary
    loop = make_loop(40.7180, -74.0119, 5000, "dark")
    facts = route_summary(loop, "dark")
"""

from __future__ import annotations

from datetime import datetime

from rtb.planner import _context, _route_json
from rtb.planner import route_summary as _route_summary
from rtb.router import plan_loop
from rtb.sun import NYC_TZ


def make_loop(lat: float, lon: float, distance_m: float, mode: str = "day",
              when: datetime | None = None, prefer_parks: bool = False, safety: float = 1.0) -> dict:
    """The lowest-risk loop within 10% of distance_m: coordinates, length, total risk, crash
    hotspots passed and segments used. Also builds the plain shortest loop for comparison."""
    when = when or datetime.now(NYC_TZ)
    ctx = _context(lat, lon, distance_m)
    hour = when.hour + when.minute / 60
    risk = ctx["model"].risk(hour, mode=mode, prefer_parks=prefer_parks)
    safe, _ = plan_loop(ctx["graph"], lat, lon, distance_m, risk, safety=safety)
    plain, _ = plan_loop(ctx["graph"], lat, lon, distance_m, risk, safety=0.0)
    out = _route_json(safe)
    out.update({"total_risk": round(safe.mean_risk * safe.length_m / 100, 1),
                "crash_hotspots_passed": len(set(safe.segment_ids) & ctx["model"].hotspots),
                "_safe": safe, "_plain": plain, "_ctx": ctx, "_when": when, "_hour": hour,
                "_start": (lat, lon)})
    return out


def route_summary(route: dict, mode: str = "day", start_name: str = "the start") -> dict:
    """Only real facts: length, minutes at 6 min/km, hotspots avoided vs. the shortest loop,
    main streets used, parks or tracks passed."""
    return _route_summary(route["_safe"], route["_plain"], route["_ctx"], start_name=start_name,
                          when=route["_when"], mode=mode, hour=route["_hour"])
