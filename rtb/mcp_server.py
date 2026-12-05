"""Run the Block as an MCP server: plan lower-crash-risk running loops from ChatGPT, Claude or
Gemini.

The route API mounts it at /mcp (rtb/api.py), so the connector URL is
    https://route-api-production-7862de6f.up.railway.app/mcp
docs/mcp.md says how to add it to each chatbot.

Two read-only tools, on the same planner and data as the app:
    plan_running_loop    our loop and the plain shortest loop from a start, with the numbers
    crash_hotspots_near  the streets near a place with the most crashes that hurt someone on
                         foot or on a bike, with violent-crime reports where they are loaded

Both come with an in-chat map (an MCP App, the open standard Claude and ChatGPT render): the
chat shows rtb/static/chat_map.html next to the answer and hands it the tool's result, so the
person sees the two loops or the hotspots on a map, and can re-plan the distance, or drag the
hour bar to plan the same loop for another hour, from the map itself. Day or dark always follows
the hour and the real sunset. Chatbots without MCP Apps still get the same numbers as text.

No AI calls happen here: the person's own chatbot reads their request and writes the answer,
so using the connector costs the team nothing in AI credits (rules-only explanation). The
planner's work (database reads, routing) runs at most RTB_MCP_MAX_CONCURRENT calls at a time
(default 2), so many chatbots at once can't use up the small database pool.

Run it on its own for testing:  python -m rtb.mcp_server   (http://127.0.0.1:8002/mcp)
"""

from __future__ import annotations

import math
import os
import re
import threading
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

import numpy as np
import requests
import shapely
from mcp.server import MCPServer
from mcp.server.apps import Apps, ResourceCsp
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import Icon, ToolAnnotations
from pydantic import Field
from typing_extensions import NotRequired, TypedDict

from rtb import ai, planner
from rtb.sun import NYC_TZ, is_dark

MAP_URL = os.getenv("RTB_MAP_URL", "https://map-production-fa049268.up.railway.app")
PUBLIC_URL = os.getenv("RTB_PUBLIC_URL", "https://route-api-production-7862de6f.up.railway.app")
MAX_CONCURRENT = int(os.getenv("RTB_MCP_MAX_CONCURRENT", "2"))
WAIT_S = 25           # how long a call waits for a free slot before saying the planner is busy
ROUTE_POINTS = 150    # at most this many points per loop: every turn, within a few meters
SIMPLIFY_DEG = 0.00004  # about 4 m: drops points along straight blocks, keeps every corner
MAPS_WAYPOINTS = 3    # Google Maps URLs: at most 3 waypoints on phone browsers, 9 elsewhere

# The in-chat map. Hosts may cache the page by its address, so a changed page gets a new
# version in its name. Its only outside requests are OpenStreetMap's tiles (as on the map site).
MAP_UI = "ui://run-the-block/map-v1.html"
STATIC = Path(__file__).parent / "static"
LEAFLET = STATIC / "vendor" / "leaflet-1.9.4"
TILE_DOMAINS = ["https://tile.openstreetmap.org"]

DATA_LIMITS = (
    "Counts are police-reported crashes that hurt or killed a pedestrian or cyclist, 311 "
    "streetlight complaints and NYPD violent-crime complaints from about the past two years "
    "(NYC Open Data). Crashes nobody reported are missing, 311 reflects who reports, and crime "
    "reports partly reflect where police patrol. Fewer reported crashes is not the same as safe."
)

INSTRUCTIONS = """\
Run the Block plans running and walking loops in New York City that pass fewer streets with
police-reported injury crashes, from NYC Open Data, and compares each loop with the plain
shortest loop of the same length. A CUNY AI Innovation Challenge project (BMCC).

- Use plan_running_loop when someone wants a run or walk route in NYC. Use
  crash_hotspots_near when they ask which streets near a place have the most crashes.
- Answer in the person's language, with the numbers the tools return: our loop vs the
  shortest loop (injury crashes passed, distance, main streets).
- Never call a route or street "safe" or "dangerous". Say "fewer reported crashes", and give
  the data_limits caveat once.
- To run it with Strava, Garmin, Komoot or a watch app, share gpx_download: a GPX file of the
  loop to import there (Runna can then use the route from Strava).
- Share open_in_run_the_block for the full map. google_maps_approx only approximates the loop
  (Google picks its own streets between a few points); route_points follows the loop's streets.
- Where the chat shows the Run the Block map with the result, it already shows both loops and
  the counts: answer in a few sentences instead of repeating every number.
- New York City only (all five boroughs where streets are loaded).
"""

apps = Apps()  # the MCP Apps extension: tools that come with the in-chat map
_slots = threading.BoundedSemaphore(MAX_CONCURRENT)
_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                             open_world_hint=False)


class Place(TypedDict):
    name: str
    lat: float
    lon: float


class Loop(TypedDict):
    km: float
    miles: float
    minutes_at_6_min_per_km: int
    main_streets: list[str]
    injury_crashes_passed: int          # crashes that hurt a pedestrian or cyclist, each street once
    streetlight_complaints_passed: int
    violent_crime_reports_passed: int | None  # None where crime data isn't loaded
    risk_score_0_to_100: int            # length-weighted rank among the streets loaded nearby


class LoopPlan(TypedDict):
    start: Place
    time: str
    hour: int                           # the hour planned for, 0-23 in New York, rounded
    after_dark: bool                    # that hour is after the real sunset
    our_loop: Loop
    shortest_loop: Loop
    fewer_injury_crashes_than_shortest: int
    summary: str
    counted: list[str]                  # the layers that shaped the route: crash, lighting, crime
    open_in_run_the_block: str
    gpx_download: str                   # the loop as a GPX file (Strava, Garmin, Komoot, watches)
    google_maps_approx: str
    route_points: list[list[float]]     # [lat, lon] along the loop, every turn within ~4 m
    shortest_route_points: list[list[float]]  # [lat, lon] along the plain shortest loop
    warnings: list[str]
    data_limits: str


class StreetCounts(TypedDict):
    street: str
    injury_crashes: int
    people_hurt: int
    lat: float                          # the street's block with the most injury crashes
    lon: float
    violent_crime_reports: NotRequired[int]


class Hotspots(TypedDict):
    place: Place
    radius_m: int
    period: str
    injury_crashes_within_radius: int
    streets: list[StreetCounts]
    open_in_run_the_block: str
    data_limits: str


@contextmanager
def _slot():
    """One planner call at a time per slot; tell the chatbot to retry instead of piling up."""
    if not _slots.acquire(timeout=WAIT_S):
        raise ToolError("Run the Block is busy with other requests right now. Try again in a minute.")
    try:
        yield
    finally:
        _slots.release()


def _find_start(place: str) -> tuple[str, float, float]:
    """(label, lat, lon) for an NYC place. Unlike the app, never falls back to BMCC: a chatbot
    should hear that the place wasn't found, not get a route somewhere else."""
    key = place.lower().strip()
    match = next((k for k in ai.PLACES if re.search(rf"\b{re.escape(k)}\b", key)), None)
    if match:
        return ai.PLACES[match]
    try:
        found = ai.geocode(place)
    except ValueError as error:  # clearly outside NYC
        raise ToolError(str(error)) from error
    except requests.RequestException as error:
        raise ToolError("The NYC address lookup didn't answer. Try again in a moment.") from error
    if not found:
        raise ToolError(f"Couldn't find '{place}' in New York City. Try a street address "
                        "(like '199 Chambers St') or a landmark or park name.")
    return found


def _when(time: str | None) -> tuple[datetime, str]:
    """The time to plan for (today in New York, now if no time), and the mode that follows
    from it: "dark" after the real sunset, else "day". There is no day / after-dark switch:
    the hour decides, like the hour bar on the map site and in the in-chat map."""
    when = datetime.now(NYC_TZ).replace(second=0, microsecond=0)
    if time:
        hour, minute = (int(x) for x in time.split(":"))
        when = when.replace(hour=hour, minute=minute)
    return when, "dark" if is_dark(when) else "day"


def _round_hour(when: datetime) -> int:
    """The hour the map's hour bar shows for a plan: 9:57 PM -> 22, like the map site."""
    return (when.hour + (1 if when.minute >= 30 else 0)) % 24


def _google_maps(points: list) -> str:
    """Walking directions around the loop through a few of its points (Google Maps URLs)."""
    start = f"{points[0][0]:.6f},{points[0][1]:.6f}"
    quarter = [points[round(len(points) * k / (MAPS_WAYPOINTS + 1))] for k in range(1, MAPS_WAYPOINTS + 1)]
    return "https://www.google.com/maps/dir/?" + urlencode({
        "api": 1, "origin": start, "destination": start, "travelmode": "walking",
        "waypoints": "|".join(f"{lat:.6f},{lon:.6f}" for lat, lon in quarter),
    })


def _points(coordinates: list) -> list[list[float]]:
    """The loop as [lat, lon] points that follow its streets (to within about 4 m), for the
    in-chat map and for chatbots that draw it. Evenly spaced points would cut corners through
    blocks; simplifying keeps every turn and drops the points along straight blocks."""
    if len(coordinates) < 3:
        return [[round(float(lat), 6), round(float(lon), 6)] for lat, lon in coordinates]
    line = shapely.LineString([(float(lon), float(lat)) for lat, lon in coordinates])
    tolerance = SIMPLIFY_DEG
    simple = line.simplify(tolerance, preserve_topology=False)
    while len(simple.coords) > ROUTE_POINTS:  # a very long or twisty loop: loosen a little
        tolerance *= 1.6
        simple = line.simplify(tolerance, preserve_topology=False)
    return [[round(lat, 6), round(lon, 6)] for lon, lat in simple.coords]


def _map_link(lat: float, lon: float, zoom: int) -> str:
    """The map site, opened on this spot (frontend/app.js reads lat, lng and z)."""
    return f"{MAP_URL}?{urlencode({'lat': round(lat, 5), 'lng': round(lon, 5), 'z': zoom})}"


def _gpx_link(name: str, lat: float, lon: float, km: float, when: datetime,
              prefer_parks: bool, avoid_busy: bool) -> str:
    """The route API's GET /route.gpx for this same loop (rtb/api.py): the planner is
    deterministic, so the file follows the same streets as the loop in the answer."""
    query = {"lat": round(lat, 6), "lon": round(lon, 6), "km": round(float(km), 2),
             "time": when.strftime("%H:%M"), "name": name[:120]}
    query.update({k: "true" for k, on in (("prefer_parks", prefer_parks), ("avoid_busy", avoid_busy)) if on})
    return f"{PUBLIC_URL}/route.gpx?{urlencode(query)}"


def _loop(r: dict) -> Loop:
    crime = r["risk"]["layers"].get("crime")
    return {
        "km": round(r["length_m"] / 1000, 2),
        "miles": round(r["length_m"] / 1609.344, 2),
        "minutes_at_6_min_per_km": int(r["minutes"]),
        "main_streets": list(dict.fromkeys(str(s) for s in r["main_streets"])),  # each once
        "injury_crashes_passed": int(r["crashes_passed"]),
        "streetlight_complaints_passed": int(r["streetlight_complaints_passed"]),
        "violent_crime_reports_passed": int(crime["count"]) if crime else None,
        "risk_score_0_to_100": int(r["risk"]["score"]),
    }


@apps.tool(resource_uri=MAP_UI, title="Plan a lower-crash-risk running loop in NYC",
           annotations=_READ_ONLY)
def plan_running_loop(
    start: Annotated[str, Field(min_length=2, max_length=200, description=(
        "Where the loop starts and ends, in New York City: a landmark, park or street address, "
        "e.g. 'BMCC', 'Washington Square Park', '350 5th Ave, Manhattan'."))],
    distance_km: Annotated[float, Field(ge=1, le=13, description=(
        "Loop length in km, 1 to 13. 5 km is about 3.1 miles; 1 mile is 1.609 km."))] = 5.0,
    time: Annotated[str | None, Field(pattern=r"^([01]?\d|2[0-3]):[0-5]\d$", description=(
        "Start time today in New York, 24-hour HH:MM, e.g. '18:30'. Leave out for now. For "
        "'tonight' or 'after dark' with no hour, pass an hour after sunset, e.g. '21:00'. "
        "Whether it's dark follows the hour and the real sunset (after dark, blocks with "
        "broken-streetlight complaints count extra)."))] = None,
    prefer_parks: Annotated[bool, Field(description="Prefer park paths and greenways.")] = False,
    avoid_busy_roads: Annotated[bool, Field(description="Stay off wide, busy roads.")] = False,
) -> LoopPlan:
    """Plan a running or walking loop in New York City that passes fewer streets with
    police-reported crashes that hurt pedestrians or cyclists, and compare it with the plain
    shortest loop of the same length. Returns both loops' numbers, a plain-English summary,
    the loop's points and map links. Usually a few seconds; a start in a part of the city
    nobody asked about recently can take up to about 30 seconds."""
    name, lat, lon = _find_start(start)
    when, mode = _when(time)
    with _slot():
        try:
            result = planner.plan(None, start=(lat, lon), start_name=name, km=distance_km,
                                  when=when, mode=mode, avoid_busy=avoid_busy_roads,
                                  prefer_parks=prefer_parks, use_llm=False, _keep=True)
        except ValueError as error:  # e.g. a start on streets the team hasn't loaded
            raise ToolError(str(error)) from error
        ours, short = planner.compare_routes(result)
    facts = result["facts"]
    return {
        "start": {"name": name, "lat": round(lat, 6), "lon": round(lon, 6)},
        "time": str(facts["time"]),
        "hour": _round_hour(when),
        "after_dark": bool(facts["dark"]),
        "our_loop": _loop(ours),
        "shortest_loop": _loop(short),
        "fewer_injury_crashes_than_shortest": max(0, int(short["crashes_passed"] - ours["crashes_passed"])),
        "summary": str(result["explanation"]),
        "counted": [str(c) for c in ours["risk"]["counted"]],
        "open_in_run_the_block": _map_link(lat, lon, 15),
        "gpx_download": _gpx_link(name, lat, lon, distance_km, when, prefer_parks, avoid_busy_roads),
        "google_maps_approx": _google_maps(ours["coordinates"]),
        "route_points": _points(ours["coordinates"]),
        "shortest_route_points": _points(short["coordinates"]),
        "warnings": [str(w) for w in result["warnings"]],
        "data_limits": DATA_LIMITS,
    }


@apps.tool(resource_uri=MAP_UI, title="Streets near an NYC place with the most reported injury crashes",
           annotations=_READ_ONLY)
def crash_hotspots_near(
    place: Annotated[str, Field(min_length=2, max_length=200, description=(
        "A New York City landmark, park or street address, e.g. 'Union Square'."))],
    radius_m: Annotated[int, Field(ge=200, le=2000, description=(
        "How far around the place to look, in meters (200 to 2000). 800 m is about half a mile."))] = 800,
    top: Annotated[int, Field(ge=1, le=20, description="How many streets to list.")] = 8,
) -> Hotspots:
    """List the streets within radius_m of an NYC place with the most police-reported crashes
    that hurt or killed a pedestrian or cyclist over about the past two years, with the number
    of people hurt and, where loaded, violent-crime reports on each street."""
    name, lat, lon = _find_start(place)
    with _slot():
        try:
            ctx = planner._context(lat, lon, planner.WARM_KM * 1000)  # same area as a 5 km loop
        except ValueError as error:
            raise ToolError(str(error)) from error
    model = ctx["model"]
    seg = model.segments
    # Each block's midpoint (by share of its length: on blocks this short, degrees are fine).
    mid = shapely.line_interpolate_point(np.asarray(seg.geometry.values), 0.5, normalized=True)
    mid_lon, mid_lat = shapely.get_x(mid), shapely.get_y(mid)
    dx = (mid_lon - lon) * 111_320 * math.cos(math.radians(lat))
    dy = (mid_lat - lat) * 110_540
    inside = np.hypot(dx, dy) <= radius_m
    near = seg.index[inside]
    mid_lat, mid_lon = mid_lat[inside], mid_lon[inside]
    if len(near) == 0:
        raise ToolError(f"No loaded streets within {radius_m} m of {name}.")

    # Name each block by its street (a sidewalk takes its street's name). Each crash belongs to
    # one block, so adding blocks up counts every crash once.
    parent = model.parent_street
    names = seg["name"].reindex([parent.get(sid, sid) for sid in near]).fillna("").to_numpy()
    rows = {"street": names,
            "injury_crashes": model.injury_crashes.reindex(near).fillna(0).to_numpy(),
            "people_hurt": model.people_hurt.reindex(near).fillna(0).to_numpy()}
    has_crime = bool(getattr(model, "has_crime", False))
    if has_crime:
        rows["violent_crime_reports"] = model.crime_reports.reindex(near).fillna(0).to_numpy()
    table, spot = {}, {}  # spot: the street's block with the most injury crashes, for the map
    for i, street in enumerate(rows["street"]):
        street = str(street).strip()
        if not street or street.lower() in ("path", "unnamed street", "sidewalk", "none", "nan"):
            continue
        entry = table.setdefault(street, {k: 0.0 for k in rows if k != "street"})
        for k in entry:
            entry[k] += float(rows[k][i])
        crashes = float(rows["injury_crashes"][i])
        if street not in spot or crashes > spot[street][0]:
            spot[street] = (crashes, round(float(mid_lat[i]), 6), round(float(mid_lon[i]), 6))
    ranked = sorted(table.items(), key=lambda kv: (-kv[1]["injury_crashes"], -kv[1]["people_hurt"]))
    streets = [{"street": street, **{k: int(round(v)) for k, v in counts.items()},
                "lat": spot[street][1], "lon": spot[street][2]}
               for street, counts in ranked[:top] if counts["injury_crashes"] > 0]
    return {
        "place": {"name": name, "lat": round(lat, 6), "lon": round(lon, 6)},
        "radius_m": radius_m,
        "period": planner._period(model.history_months),
        "injury_crashes_within_radius": int(model.injury_crashes.reindex(near).fillna(0).sum()),
        "streets": streets,
        "open_in_run_the_block": _map_link(lat, lon, 16),
        "data_limits": DATA_LIMITS,
    }


def map_page() -> str:
    """The in-chat map as one self-contained page: Leaflet pasted in, so hosts load no scripts
    from anywhere else."""
    page = (STATIC / "chat_map.html").read_text(encoding="utf-8")
    page = page.replace("/*__LEAFLET_CSS__*/", (LEAFLET / "leaflet.css").read_text(encoding="utf-8"))
    return page.replace("/*__LEAFLET_JS__*/", (LEAFLET / "leaflet.js").read_text(encoding="utf-8"))


apps.add_html_resource(
    MAP_UI, map_page(), name="run_the_block_map", title="Run the Block map",
    description="Our loop next to the plain shortest loop, or the crash hotspots near a place, "
                "on an OpenStreetMap map, with the counts.",
    csp=ResourceCsp(resource_domains=TILE_DOMAINS),  # map tiles; no other outside requests
    prefers_border=True,
)

mcp = MCPServer(
    "Run the Block",
    title="Run the Block: lower-crash-risk running loops in NYC",
    instructions=INSTRUCTIONS,
    website_url=MAP_URL,
    icons=[Icon(src=f"{PUBLIC_URL}/icon.png", mime_type="image/png", sizes=["512x512"])],
    version="1.1.0",
    extensions=[apps],
)


def http_app():
    """The /mcp web app. Stateless JSON: each call stands alone, so a redeploy or a second
    Railway replica needs no shared session state.

    DNS-rebinding protection is off on purpose: it shields servers on a person's own machine
    from web pages, by rejecting Host names it doesn't know. This server is public, read-only
    and needs no login, so it protects nothing here, and an unexpected Host (a custom domain,
    a proxy) would only break the connector."""
    return mcp.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


class MountedMCP:
    """/mcp for app.mount() in rtb/api.py. A fresh MCP app each time the API starts: its
    session manager can run only once, and tests start the API several times."""

    def __init__(self) -> None:
        self._app = None

    @asynccontextmanager
    async def running(self):
        self._app = http_app()
        async with mcp.session_manager.run():
            yield
        self._app = None

    async def __call__(self, scope, receive, send):
        if self._app is None:  # the API's lifespan hasn't started (or has stopped)
            from starlette.responses import PlainTextResponse
            await PlainTextResponse("MCP not started", status_code=503)(scope, receive, send)
            return
        await self._app(scope, receive, send)


if __name__ == "__main__":
    import uvicorn
    from dotenv import load_dotenv

    load_dotenv()
    if os.getenv("RTB_SYNTHETIC") == "1":
        from rtb.data import synthetic_city
        planner.prepare(synthetic_city())
    uvicorn.run(http_app(), host="127.0.0.1", port=int(os.getenv("PORT", "8002")))
