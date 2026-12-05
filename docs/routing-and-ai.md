# Routing and AI (Parts 4 and 5 of the build guide)

Owner: Luigui (Person 2). Read-only: it never writes to the shared database.

## Where each guide step lives

| Guide step | Call it with | Code |
|---|---|---|
| 16 Mode weights | `MODES` table (day / dark / heat + park bonus) | `rtb/risk.py` |
| 17 Local graph, safest path | `routing.graph.load_area(lat, lon, radius_m)`, `routing.graph.safest_path(start, end, mode)` | `rtb/data.py`, `rtb/router.py` |
| 18 Loops | `routing.loops.make_loop(lat, lon, distance_m, mode)` | `rtb/router.py` |
| 19 Route facts | `routing.loops.route_summary(loop, mode)`; weight versions: `scripts/compare_modes.py` | `rtb/planner.py` |
| 20 Crash risk model | `python scripts/train_risk_model.py` → `reports/risk_model_report.md` | `rtb/ml.py` |
| 22 Plain-English input | `ai.parse.parse_request(text)` | `rtb/ai.py` |
| 23 "Why this route" | `ai.explain.explain_route(facts)` (template backup built in) | `rtb/ai.py` |
| Everything in one call | `rtb.plan(text, start=, km=, when=, mode=, avoid_busy=, prefer_parks=)` | `rtb/planner.py` |

Tables read: `street_segments`, `crashes`, `streetlight_complaints` (already matched to
`segment_id` by the data loaders) and `running_tracks` if loaded.

## For the Streamlit app (Part 6)

```python
from rtb import plan

result = plan("5k loop from Washington Square Park tonight")           # the text box
result = plan(start=(lat, lon), km=5, mode="dark", prefer_parks=True)  # buttons / map click
```

| Key | What it is |
|---|---|
| `request` | What we understood: `start_name`, `start` [lat, lon], `km`, `miles`, `when`, `mode`, `avoid_busy`, `prefer_parks`, `parsed_by` |
| `route` | Our loop: `km`, `mean_risk`, `streets`, `coords` [[lat, lon], ...] for `folium.PolyLine` (green `#0B7A55`), `geojson` with a `risk` value per block |
| `plain_route` | Same shape: the plain shortest loop. Show it grey and dashed |
| `facts` | Step 19 facts for the right-hand panel: `route_km`, `minutes_at_6_min_per_km`, `injury_crashes_passed` and `plain_route_injury_crashes_passed` (what the summary quotes), `risk_score_reduction_pct` (the drop in the average risk score, not a share of crashes), `crash_hotspots_avoided`, `park_and_greenway_km`, `running_tracks_passed`, `main_streets`, ... |
| `explanation` | The "Why this route" text, in the language the runner typed |
| `warnings` | Show under the map |

`plan()` raises `ValueError` with a friendly message (start outside NYC, no streets loaded
there yet): show `str(error)`. Wrap calls in `st.spinner`: the first request in a new area loads
its streets (a few seconds); later ones reuse them.

## For the app page (`frontend/`, Leaflet)

Run `uvicorn rtb.api:app --port 8001` (port 8001, because the map page itself runs on 8000) and set `planUrl: "http://localhost:8001/plan"` in
`frontend/config.js`. The page POSTs the JSON described in `frontend/README.md` ("The /plan
API") and gets that exact shape back: `request`, `route`, `shortest`, `alternatives`, `comparison`,
`explanation`, `warnings`. `alternatives` are up to 2 more loops from the directions
`plan_loop` already tried, picked by `router.distinct_alternatives`: lowest risk first, within
the same length rule, each sharing at most half its blocks (`MAX_SHARED`) with the route and
with each other. Problems come back as `{"error": "..."}`.

- `mode`: `"day"`, `"night"` or `"heat"`, used only when no `hour` comes (old `?mode=night`
  links): night at noon plans for 9 PM tonight, so the crash timing matches the mode; the
  chosen time is in `request.time`. The page has no day / after-dark buttons any more.
- `hour`: optional 0–23 from the page's time slider. Plans for that hour today and sets day or
  dark by the real sunset (`is_dark`). Plans are per hour: without `hour`, now is rounded to the
  nearest hour. A time in the text wins.
- `risk.score` (0–100) and each layer's `value` (0–1) follow guide Step 12: per meter of street,
  ranked against the streets loaded around the start (0 = fewest reported problems, 1 = most),
  averaged along the route by length. `heat` is `null` until heat data is loaded.
- `crashes_passed`: crashes that hurt a pedestrian or cyclist on the streets the loop uses
  (each street counted once; sidewalks count with their street). `streetlight_complaints_passed`
  likewise, from 311.
- If `text` is given, what it says wins over the form; the form fills in the rest.

`GET /plan?text=...` or `GET /plan?lat=..&lon=..&km=5&mode=dark` still returns the fuller
debugging shape above. Before putting the API online, set `RTB_ALLOWED_ORIGINS` to the site's
address.

`GET /route.gpx?lat=..&lon=..&km=5&time=21:00` returns the same route as a GPX 1.1 file
(`rtb/gpx.py`; optional `prefer_parks`, `avoid_busy`, `end_lat`/`end_lon`, and `name` for the
title), to import into Strava, Garmin Connect, Komoot or a watch app. The connector links to
it; the map site writes the same file in the browser (`frontend/gpx.js`).

## For chatbots (MCP connector)

The API also serves an MCP connector at `/mcp` (`rtb/mcp_server.py`): add
`https://route-api-production-7862de6f.up.railway.app/mcp` to ChatGPT, Claude or Gemini and ask
for a route in a chat. Two read-only tools, `plan_running_loop` and `crash_hotspots_near`, on
the same planner, with no AI calls on our side. In Claude and ChatGPT both tools come with an
interactive map in the chat (MCP Apps, `rtb/static/chat_map.html`): our loop over the shortest
loop, with distance buttons and an hour bar to re-plan it. Setup per chatbot and how
the map works: `docs/mcp.md`.

## How it works (for the slides)

- **Risk per block, per hour:** severity-weighted crashes per 100 m (a crash that hurt a
  pedestrian or cyclist counts 5x a car-only crash, a death 25x), pulled toward the area average
  for blocks with little data (empirical Bayes) so one crash on a tiny block doesn't look extreme,
  and spread over the hours of the day. Unknown crash times (logged as 00:00) are spread evenly.
- **After dark:** decided by the sun's real position; 311 streetlight complaints per 100 m add risk.
- **Sidewalks and crossings** take their street's risk; **car-free paths** (parks, greenways) get
  the park bonus by day and count as poorly lit at night.
- **Crash model (Step 20):** one row per block per quarter; features only from earlier quarters;
  trained on older quarters, tested on the 2 newest; logistic regression and gradient boosting vs.
  the rule "had an injury crash last year"; precision, recall, average precision; errors by
  borough. Its predictions are blended with each block's own history in the route risk.
- **Reported violent crime** (`crime_complaints`, from `scripts/load_crime.py`): NYPD
  complaints of robbery, assault, sex crimes and murder in outdoor public places, per 100 m,
  by hour, shrunk like crashes. Weighted by severity (murder 3, rape 2, other sex crimes 1.5,
  robbery and felony assault 1, misdemeanor assault 0.5). It counts x0.25 in daytime and x0.5
  after dark, set by the mode alone (there is no avoid-crime setting). Per hour, violent crime is as common in daylight as after dark, but busier daytime
  streets mean less risk for each runner. Kept below crashes on purpose: complaints are higher
  where police patrol more, so they partly measure policing. If the table is missing, routes
  work without it.
- **Loops:** triangle loops in 12 directions, cost = length x (1 + risk), reused blocks cost 4x,
  resized to within 10% of the distance; the lowest-risk one wins.
- **Start to end (A to B):** with an end address (`end` in POST /plan, or "from A to B" /
  "end at B" in the text) the route is the lowest-cost path between the two, same cost, and the
  plain shortest path is the comparison (`router.safest_path`). Alternatives: the blocks already
  offered cost 4x, so the next path goes around them; kept if it shares at most half its blocks
  and is at most 30% longer (`router.alternative_paths`). The streets loaded are the area around
  the midpoint. An end 150 m to 10 km away (straight line) is planned; an end not found is an
  error, never BMCC. Across the water the loaded streets don't connect yet, so those ends get a
  clear error.
- **AI:** Gemini (Claude as automatic backup) reads the request and writes the explanation from
  the facts only; NYC GeoSearch finds the start place; rules take over if every AI fails.
  A start the search can't match word for word (a nickname like "nyu third north", which it
  answered with North Third Street in Brooklyn) goes to the AI for a street address, which
  GeoSearch then finds; the start box shows both ("NYU Third Avenue North (75 3 Avenue)").
  An unsure AI answers nothing and the search's answer stays (`ai.geocode`, `ai.ai_address`).
  Only whole words count as a full match: "the met" fits Metro Tech ("met" starts "Metro"),
  so it still goes to the AI. The page also suggests places while the runner types
  (`frontend/suggest.js`, GeoSearch autocomplete); a picked suggestion is always a full match.
  Model: gemini-3.6-flash with minimal thinking, about 1 s per call (gemini-3.8-flash took
  17 s and ran out of quota). Each AI call gets 8 s, and a provider that fails is skipped for
  60 s, so a plan never waits on a broken AI twice (`LLM_TIMEOUT_S`, `LLM_COOLDOWN_S`).
  Our free Gemini key answers only a few calls a minute (HTTP 429 after that), so the
  deployed API also has an OpenAI key: `gpt-4.1-mini` answers whenever Gemini is resting.
- **Warm-up:** when the API starts, a background thread loads the streets around BMCC,
  Washington Square Park and Times Square (5 km band), so the first route there takes a few
  seconds instead of ~12. `RTB_WARM_UP=0` turns it off.

First real result (Manhattan, risk formula before the Step 20 model): the 10% of street length
ranked riskiest held 73% of the pedestrians and cyclists hurt in the next 3 months (Sep-Dec 2026),
vs. 62% ranking by raw crash counts and about 10% at random.

Step 20 model on the real Manhattan data (`reports/risk_model_report.md`): tested on the 2 newest
quarters it never saw (Jun-Dec 2026). With the same number of flags, gradient boosting caught 58%
of the blocks that went on to have a pedestrian or cyclist injury crash, against 52% for the rule
"had an injury crash in the last year" (average precision 0.246 vs 0.158). Only 3% of
block-quarters had one, so accuracy alone would mislead. A modest gain: history only goes so far,
and foot-traffic counts would help most.

## Commands

```bash
pip install -r requirements.txt
cp .env.example .env                                   # then fill it in
python scripts/plan_route.py --pitch                   # 5 km from BMCC, 7 AM vs 9 PM + route_map.html
python scripts/plan_route.py --pitch --start "Prospect Park"
python scripts/train_risk_model.py                     # Step 20 report + scores for the planner
python scripts/compare_modes.py                        # Step 19 weight versions
python scripts/validate_risk.py                        # holdout test of the risk formula
python -m pytest -q                                    # tests, no database needed
uvicorn rtb.api:app --port 8001                        # web API
```

## Known limits (say them out loud: Ethics & Equity)

- Crashes are police-reported; 311 shows where people **report** broken lights, not every broken
  light, so neighborhoods that report less look better lit than they are.
- No foot-traffic data: a busy block with many runners can look riskier than a quiet one.
- Risk is relative and historical. The app says "fewer reported crashes", never "safe".
- Park paths are assumed less lit at night; there is no park-lighting data yet.
- Near a borough edge or the water, a loop can come out shorter or squarer than asked; the
  response then includes a warning with the real length.
- Streets are loaded for Manhattan and Brooklyn only. A start or end that GeoSearch places in
  Queens, the Bronx or Staten Island gets "... is coming soon" (`ai.SUPPORTED_BOROUGHS`,
  `ai.check_borough`); the page's suggestions tag those places "Coming soon".
- Heat mode has weights but no heat data loaded yet. "End at a track" isn't supported yet.
