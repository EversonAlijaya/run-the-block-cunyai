"""Loop routing: from a start point, build a loop of about the requested distance that keeps
the total risk low.

How a loop is built:
  - Pick two turn-around points so that start -> A -> B -> start is a triangle of the right size.
    Try 12 directions (every 30 degrees).
  - Connect the three points with the cheapest path, where a block's cost is
        length x (1 + safety x risk)
    so a block twice as risky "feels" longer, and the router walks around it if a detour is cheap.
    safety = 0 gives the plain shortest-distance loop a normal running app would give.
  - Blocks already used earlier in the loop cost 4x, so the loop does not go out and back.
  - Resize the triangle until the loop is within 10% of the asked distance.
  - Keep the candidate with the lowest average risk per metre.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import networkx as nx
import numpy as np
import pandas as pd

from rtb.data import CityData

M_PER_DEG_LAT = 110_540
REUSE_PENALTY = 4.0
GRID_DETOUR = 1.27      # walking a street grid is ~27% longer than a straight line
LENGTH_TOLERANCE = 0.10
N_DIRECTIONS = 12


@dataclass
class Route:
    segment_ids: list[str]
    coords: list[tuple[float, float]]      # (lat, lon) in walking order, ready for Folium
    length_m: float
    mean_risk: float                       # length-weighted average risk index
    streets: list[str]                     # street names in order, repeats removed
    bearing_deg: float
    safety: float
    risk_by_segment: list[float] = field(default_factory=list)
    segment_coords: list[list[tuple[float, float]]] = field(default_factory=list)  # (lat, lon) per block

    @property
    def miles(self) -> float:
        return self.length_m / 1609.344


class StreetGraph:
    def __init__(self, city: CityData):
        seg = city.segments
        minx, miny, maxx, maxy = seg.total_bounds
        self.lat0, self.lon0 = (miny + maxy) / 2, (minx + maxx) / 2
        self.m_per_deg_lon = 111_320 * math.cos(math.radians(self.lat0))

        G = nx.MultiGraph()
        votes: dict[int, dict[tuple, int]] = {}
        for row in seg.itertuples():
            a, b, key = int(row.u), int(row.v), int(row.key)
            coords = list(row.geometry.coords)
            G.add_edge(a, b, key=key, segment_id=row.segment_id, length=float(row.length_m),
                       name=row.name if isinstance(row.name, str) else None,
                       is_street=bool(row.is_street), coords=coords)
            for node in (a, b):
                for end in (coords[0], coords[-1]):
                    p = (round(end[0], 7), round(end[1], 7))
                    votes.setdefault(node, {}).setdefault(p, 0)
                    votes[node][p] += 1
        # A node's position is the endpoint shared by its segments (most votes).
        self.pos = {n: max(v.items(), key=lambda kv: kv[1])[0] for n, v in votes.items()}
        # Route only on the biggest connected piece of the network.
        biggest = max(nx.connected_components(G), key=len)
        self.G = G.subgraph(biggest).copy()
        self.nodes = np.array(list(self.G.nodes))
        self.xy = np.array([self.to_xy(*self.pos[n][::-1]) for n in self.nodes])

    def to_xy(self, lat: float, lon: float) -> tuple[float, float]:
        return ((lon - self.lon0) * self.m_per_deg_lon, (lat - self.lat0) * M_PER_DEG_LAT)

    def nearest_node(self, x: float, y: float, exclude: set | None = None) -> int:
        d = (self.xy[:, 0] - x) ** 2 + (self.xy[:, 1] - y) ** 2
        if exclude:
            d = np.where(np.isin(self.nodes, list(exclude)), np.inf, d)
        return int(self.nodes[int(np.argmin(d))])

    def distance_to_network_m(self, lat: float, lon: float) -> float:
        x, y = self.to_xy(lat, lon)
        return float(np.sqrt(((self.xy - (x, y)) ** 2).sum(axis=1)).min())


def _leg(g: StreetGraph, s: int, t: int, risk: dict, safety: float, used: set):
    def cost(attrs: dict) -> float:
        c = attrs["length"] * (1 + safety * risk.get(attrs["segment_id"], 1.0))
        return c * (REUSE_PENALTY if attrs["segment_id"] in used else 1.0)

    nodes = nx.shortest_path(g.G, s, t, weight=lambda u, v, d: min(cost(a) for a in d.values()))
    edges = []
    for u, v in zip(nodes[:-1], nodes[1:]):
        attrs = min(g.G[u][v].values(), key=cost)
        edges.append((u, v, attrs))
    return edges


def _loop(g: StreetGraph, start: int, bearing: float, radius: float, risk: dict, safety: float):
    sx, sy = g.xy[np.where(g.nodes == start)[0][0]]
    pts = []
    for off in (-30, 30):
        ang = math.radians(bearing + off)
        pts.append(g.nearest_node(sx + radius * math.sin(ang), sy + radius * math.cos(ang),
                                  exclude={start, *pts}))
    a, b = pts
    used: set = set()
    edges = []
    for s, t in ((start, a), (a, b), (b, start)):
        leg = _leg(g, s, t, risk, safety, used)
        used |= {e[2]["segment_id"] for e in leg}
        edges += leg
    return edges


def _to_route(g: StreetGraph, edges, risk: dict, bearing: float, safety: float) -> Route:
    coords, seg_ids, names, risks, seg_coords, total, weighted = [], [], [], [], [], 0.0, 0.0
    for u, v, attrs in edges:
        pts = attrs["coords"]
        pu = g.pos[u]
        if (pts[0][0] - pu[0]) ** 2 + (pts[0][1] - pu[1]) ** 2 > (pts[-1][0] - pu[0]) ** 2 + (pts[-1][1] - pu[1]) ** 2:
            pts = pts[::-1]
        coords += [(lat, lon) for lon, lat in (pts if not coords else pts[1:])]
        seg_coords.append([(lat, lon) for lon, lat in pts])
        r = risk.get(attrs["segment_id"], 1.0)
        seg_ids.append(attrs["segment_id"])
        risks.append(r)
        total += attrs["length"]
        weighted += attrs["length"] * r
        name = attrs["name"] or ("path" if not attrs["is_street"] else "unnamed street")
        if not names or names[-1] != name:
            names.append(name)
    return Route(seg_ids, coords, total, weighted / total if total else 0.0, names, bearing, safety,
                 risks, seg_coords)


def plan_loop(g: StreetGraph, lat: float, lon: float, target_m: float, risk: pd.Series,
              safety: float = 1.0) -> tuple[Route, list[Route]]:
    """Best loop and every candidate tried (for debugging and the 'why' explanation)."""
    risk_d = risk.to_dict()
    start = g.nearest_node(*g.to_xy(lat, lon))
    candidates = []
    for i in range(N_DIRECTIONS):
        bearing = i * 360 / N_DIRECTIONS
        radius = target_m / (3 * GRID_DETOUR)
        route = None
        for _ in range(6):
            try:
                route = _to_route(g, _loop(g, start, bearing, radius, risk_d, safety), risk_d, bearing, safety)
            except nx.NetworkXNoPath:
                route = None
                break
            error = route.length_m / target_m - 1
            if abs(error) <= LENGTH_TOLERANCE:
                break
            radius /= 1 + error
        if route is not None:
            candidates.append(route)
    if not candidates:
        raise ValueError("Could not build a loop from this start point.")

    def length_error(r: Route) -> float:
        return abs(r.length_m / target_m - 1)

    # Guide Step 18: keep the loop within 10% of the target. Only if no direction manages
    # that (near water or the edge of the loaded streets) accept 15%, then anything.
    close = ([r for r in candidates if length_error(r) <= LENGTH_TOLERANCE]
             or [r for r in candidates if length_error(r) <= LENGTH_TOLERANCE * 1.5]
             or candidates)
    if safety > 0:
        best = min(close, key=lambda r: r.mean_risk * (1 + length_error(r)))
    else:
        best = min(close, key=length_error)  # a plain app only cares about the distance
    return best, candidates


def safest_path(g: StreetGraph, start: tuple[float, float], end: tuple[float, float],
                risk: pd.Series, safety: float = 1.0) -> Route:
    """Step 17: the lowest-risk path from start to end (lat, lon). safety = 0 = shortest path."""
    risk_d = risk.to_dict()
    s = g.nearest_node(*g.to_xy(*start))
    t = g.nearest_node(*g.to_xy(*end), exclude={s})
    return _to_route(g, _leg(g, s, t, risk_d, safety, set()), risk_d, bearing=float("nan"), safety=safety)
