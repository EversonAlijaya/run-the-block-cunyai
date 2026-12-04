"""A small web API so any frontend (the Leaflet page, Streamlit, a phone) can ask for a route.

Run from the project folder:
    uvicorn rtb.api:app --port 8000                 # real data from Supabase (.env)
    RTB_SYNTHETIC=1 uvicorn rtb.api:app --port 8000 # fake grid, no database needed

Then:
    GET http://localhost:8000/plan?text=5k loop from Washington Square Park tonight
    GET http://localhost:8000/plan?lat=40.718&lon=-74.0119&km=5&time=21:00&mode=dark&prefer_parks=true
Values in the query override what the text says. The answer is the same JSON as rtb.plan()
(see docs/routing-and-ai.md). The route is in route.coords ([lat, lon] pairs, ready for
L.polyline) and route.geojson (one feature per block with a risk value, for L.geoJSON).

Security: the API only reads data and never returns keys. Each /plan call can use two AI
calls, so before putting it on the internet set RTB_ALLOWED_ORIGINS to the site's address
instead of the default "*" (any site), so other sites can't spend your AI credits.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from rtb.planner import plan, prepare
from rtb.sun import NYC_TZ

load_dotenv()  # read .env before /health reports which AI keys are set


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.getenv("RTB_SYNTHETIC") == "1":
        from rtb.data import synthetic_city
        prepare(synthetic_city())
    else:
        prepare()  # preloads only if RTB_BOROUGHS is set; otherwise each area loads on first use
    yield


app = FastAPI(title="Run the Block route API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("RTB_ALLOWED_ORIGINS", "*").split(",")],
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    from rtb import ai
    from rtb.planner import _state
    city = _state.get("city")
    return {"ok": True, "data": city.source if city else "loads the area around each start",
            "segments_preloaded": len(city.segments) if city else 0, "ai_providers": ai.providers()}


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
