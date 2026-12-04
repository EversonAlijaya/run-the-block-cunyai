"""Build guide Step 17: local graph and safest path.

    from routing.graph import load_area, safest_path
    area = load_area(40.7180, -74.0119, 3000)                 # streets within 3 km, scored
    path = safest_path((40.7180, -74.0119), (40.7308, -73.9973), "dark")
"""

from __future__ import annotations

from datetime import datetime

from rtb.planner import _context
from rtb.router import safest_path as _safest_path
from rtb.sun import NYC_TZ


def load_area(lat: float, lon: float, radius_m: float) -> dict:
    """Streets within about radius_m of the point, with crash and streetlight scores attached.
    Returns {"city", "model", "graph", ...}; cached, so the same area loads only once."""
    return _context(lat, lon, target_m=max(0.0, 2 * (radius_m - 1000.0)))


def safest_path(start: tuple[float, float], end: tuple[float, float], mode: str = "day",
                when: datetime | None = None, safety: float = 1.0) -> dict:
    """Lowest-risk path from start to end (lat, lon), plus the shortest path to compare."""
    when = when or datetime.now(NYC_TZ)
    span = ((start[0] - end[0]) ** 2 + (start[1] - end[1]) ** 2) ** 0.5 * 111_000
    ctx = load_area((start[0] + end[0]) / 2, (start[1] + end[1]) / 2, span / 2 + 1500)
    risk = ctx["model"].risk(when.hour + when.minute / 60, mode=mode)
    safe = _safest_path(ctx["graph"], start, end, risk, safety)
    short = _safest_path(ctx["graph"], start, end, risk, 0.0)
    return {mode: {"length_m": round(r.length_m), "mean_risk": round(r.mean_risk, 2),
                   "total_risk": round(r.mean_risk * r.length_m / 100, 1), "coords": r.coords,
                   "streets": r.streets}
            for mode, r in (("safest", safe), ("shortest", short))}
