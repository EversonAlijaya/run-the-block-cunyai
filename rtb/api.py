"""A small web API so any frontend (the Leaflet page, Streamlit, a phone) can ask for a route.

Run from the project folder:
    uvicorn rtb.api:app --port 8001                 # real data from Supabase (.env)
    RTB_SYNTHETIC=1 uvicorn rtb.api:app --port 8001 # fake grid, no database needed

Then:
    GET http://localhost:8001/plan?text=5k loop from Washington Square Park tonight
    GET http://localhost:8001/plan?lat=40.718&lon=-74.0119&km=5&time=21:00&mode=dark&prefer_parks=true
Values in the query override what the text says. The answer is the same JSON as rtb.plan()
(see docs/routing-and-ai.md). The route is in route.coords ([lat, lon] pairs, ready for
L.polyline) and route.geojson (one feature per block with a risk value, for L.geoJSON).

The MCP connector (rtb/mcp_server.py) is mounted at /mcp: add
https://<this host>/mcp to ChatGPT, Claude or Gemini to plan routes from a chat (docs/mcp.md).

Security: the API only reads data and never returns keys. Each /plan call can use two AI
calls, so before putting it on the internet set RTB_ALLOWED_ORIGINS to the site's address
instead of the default "*" (any site), so other sites can't spend your AI credits.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware

from rtb.mcp_server import MountedMCP
from rtb.public_pages import router as public_pages
from rtb import gpx
from rtb.planner import compare_routes, plan, plan_for_app, prepare
from rtb.sun import NYC_TZ

load_dotenv()  # read .env before /health reports which AI keys are set


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.getenv("RTB_SYNTHETIC") == "1":
        from rtb.data import synthetic_city
        prepare(synthetic_city())
    else:
        prepare()  # preloads only if RTB_BOROUGHS is set; otherwise each area loads on first use
        from rtb.planner import preload_boroughs, preload_setting, warm_up
        if preload_setting():  # whole boroughs (RTB_PRELOAD_BOROUGHS), in the background
            threading.Thread(target=preload_boroughs, daemon=True, name="preload").start()
        elif os.getenv("RTB_WARM_UP", "1") != "0":  # load common starts in the background
            threading.Thread(target=warm_up, daemon=True, name="warm-up").start()
    async with mcp_app.running():  # the /mcp connector's sessions live as long as the API
        yield


mcp_app = MountedMCP()
app = FastAPI(title="Run the Block route API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("RTB_ALLOWED_ORIGINS", "*").split(",")],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


app.include_router(public_pages)  # /privacy, /terms, /support, /icon.png, store domain checks


@app.exception_handler(RequestValidationError)
async def friendly_validation_error(_request: Request, exc: RequestValidationError):
    """Bad input -> {"error": "..."} (what the app page shows), plus FastAPI's usual detail."""
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(x) for x in first.get("loc", []) if x not in ("body", "query"))
    message = f"{field}: {first.get('msg', 'invalid value')}" if field else first.get("msg", "Invalid request")
    return JSONResponse({"error": message, "detail": exc.errors()}, status_code=422)


@app.get("/health")
def health() -> dict:
    from rtb import ai
    from rtb.planner import _areas, _boroughs, _state, preload_setting
    city = _state.get("city")
    return {"ok": True, "data": city.source if city else "loads the area around each start",
            "segments_preloaded": len(city.segments) if city else 0, "ai_providers": ai.providers(),
            "gemini_model": ai.gemini_model() if os.getenv("GEMINI_API_KEY") else None,
            "openai_model": (os.getenv("OPENAI_MODEL", ai.OPENAI_DEFAULT_MODEL)
                             if os.getenv("OPENAI_API_KEY") else None),
            "ai_resting": sorted(p for p, t in ai._down_until.items() if t > time.monotonic()),
            "areas_loaded": len(_areas), "mcp": "/mcp",
            "boroughs_preloaded": sorted(_boroughs), "boroughs_to_preload": preload_setting()}


@app.get("/plan")
def plan_route(
    text: str | None = Query(None, max_length=300, description="What the runner typed"),
    lat: float | None = Query(None, ge=40.4, le=41.0),
    lon: float | None = Query(None, ge=-74.3, le=-73.6),
    km: float | None = Query(None, ge=1.0, le=13.0, description="3, 5, 10..."),
    miles: float | None = Query(None, ge=0.5, le=8.0),
    time: str | None = Query(None, pattern=r"^([01]?\d|2[0-3]):[0-5]\d$", description="HH:MM today"),
    mode: str | None = Query(None, pattern="^(day|dark|heat)$", description="default: from the time"),
    avoid_busy: bool | None = None,
    prefer_parks: bool | None = None,
    ai: bool = Query(True, description="false = rules only, no AI calls"),
) -> dict:
    if (lat is None) != (lon is None):
        raise HTTPException(400, "Send both lat and lon, or neither.")
    when = None
    if time:
        h, m = (int(x) for x in time.split(":"))
        when = datetime.now(NYC_TZ).replace(hour=h, minute=m, second=0, microsecond=0)
    try:
        return plan(text, start=(lat, lon) if lat is not None else None, km=km, miles=miles,
                    when=when, mode=mode, avoid_busy=avoid_busy, prefer_parks=prefer_parks,
                    use_llm=ai)
    except ValueError as error:  # e.g. start point outside the loaded streets
        raise HTTPException(422, str(error)) from error


# ---------- GET /route.gpx: our route as a file for Strava, Garmin, Komoot or a watch ----------
@app.get("/route.gpx")
def route_gpx(
    lat: float = Query(..., ge=40.4, le=41.0),
    lon: float = Query(..., ge=-74.3, le=-73.6),
    km: float = Query(5.0, ge=1.0, le=13.0),
    time: str | None = Query(None, pattern=r"^([01]?\d|2[0-3]):[0-5]\d$", description="HH:MM today"),
    avoid_busy: bool = False,
    prefer_parks: bool = False,
    end_lat: float | None = Query(None, ge=40.4, le=41.0),
    end_lon: float | None = Query(None, ge=-74.3, le=-73.6),
    name: str | None = Query(None, max_length=120, description="The start's name, for the file's title"),
    end_name: str | None = Query(None, max_length=120),
) -> Response:
    """The same route GET /plan gives for these settings, as a GPX file (rtb/gpx.py). The
    chatbot connector links here (plan_running_loop's gpx_download), so a loop planned in a chat
    can go to Strava, Garmin Connect, Komoot or a watch app; Runna can use it through Strava.
    No AI calls: the planner's rules write the description."""
    if (end_lat is None) != (end_lon is None):
        raise HTTPException(400, "Send both end_lat and end_lon, or neither.")
    when = None
    if time:
        h, m = (int(x) for x in time.split(":"))
        when = datetime.now(NYC_TZ).replace(hour=h, minute=m, second=0, microsecond=0)
    end = (end_lat, end_lon) if end_lat is not None else None
    try:
        result = plan(None, start=(lat, lon), km=km, when=when, avoid_busy=avoid_busy,
                      prefer_parks=prefer_parks, start_name=name, end=end, end_name=end_name,
                      use_llm=False, _keep=True)
        ours, short = compare_routes(result)
    except ValueError as error:  # e.g. a start on streets the team hasn't loaded
        raise HTTPException(422, str(error)) from error
    planned = datetime.fromisoformat(result["request"]["when"])
    hour = (planned.hour + (1 if planned.minute >= 30 else 0)) % 24
    ours_km, short_km = ours["length_m"] / 1000, short["length_m"] / 1000
    title = gpx.gpx_name(name or "My start", ours_km, hour, end_name if end else None)
    desc = (f"{ours['crashes_passed']} police-reported injury crashes on these streets, against "
            f"{short['crashes_passed']} on the plain shortest {'route' if end else 'loop'} "
            f"({ours_km:.1f} km vs {short_km:.1f} km). Planned with NYC Open Data. Fewer reported "
            "crashes is not the same as safe.")
    body = gpx.to_gpx(ours["coordinates"], name=title, description=desc)
    return Response(body, media_type="application/gpx+xml",
                    headers={"Content-Disposition": f'attachment; filename="{gpx.filename(title)}"'})


# ---------- POST /plan: the app page's contract (frontend/README.md, "The /plan API") ----------

class StartIn(BaseModel):
    address: str | None = Field(None, max_length=200)


class PreferencesIn(BaseModel):
    avoid_busy_roads: bool = False
    prefer_parks: bool = False
    end_at_track: bool = False


class PlanIn(BaseModel):
    text: str | None = Field(None, max_length=300)
    start: StartIn = StartIn()
    # An end address: a route from start to end instead of a loop (distance_km is then unused).
    end: StartIn | None = None
    distance_km: float = Field(5, ge=1, le=13)
    mode: str = Field("day", pattern="^(day|night|dark|heat)$")
    # The page's time slider: plan for this hour today (0-23). Day or after dark then follows
    # the real sunset, not `mode`. None = now, rounded to the nearest hour.
    hour: int | None = Field(None, ge=0, le=23)
    preferences: PreferencesIn = PreferencesIn()


@app.post("/plan")
def plan_route_for_app(body: PlanIn, ai: bool = Query(True, description="false = rules only")):
    """Same planner, answered in the shape the app page expects. Problems come back as
    {"error": "..."} so the page can show them."""
    try:
        return plan_for_app(body.model_dump(), use_llm=ai)
    except ValueError as error:  # outside NYC, no streets loaded there, bad field
        return JSONResponse({"error": str(error)}, status_code=422)
    except Exception as error:  # keep the page usable; details go to the server log
        print(f"[rtb.api] /plan failed: {type(error).__name__}: {error}")
        if type(error).__name__ == "OperationalError":  # database full or unreachable
            return JSONResponse({"error": "The street database is busy right now. Try again in "
                                          "a minute."}, status_code=503)
        return JSONResponse({"error": "The route planner hit a problem. Try again, or pick "
                                      "another start point."}, status_code=500)


# ---------- /mcp: the MCP connector (rtb/mcp_server.py) ----------
# Mounted last at "/" so every route above matches first; the MCP app answers only /mcp.
app.mount("/", mcp_app)
