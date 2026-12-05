# Run the Block: app layout

The app page from Part 6 of the build guide (Steps 24 to 27), as plain HTML, CSS and
JavaScript around a Leaflet map. No build step and no npm: Leaflet and the `leaflet.heat`
plugin load from unpkg.

- **Top:** the name. There are no day / after-dark buttons: the time slider's hour decides.
- **Time slider** (top left of the map): plan the same loop for any hour of the day, one hour
  at a time. Letting go re-plans; day or dark follows the real sunset for that hour. The line under
  it says how many percent fewer injury crashes and violent-crime reports the route passes than
  the shortest loop at that hour.
- **Left:** "Ask in plain English", start address, distance (3K / 5K / 10K / other),
  preferences, and **Find my route**.
- **Middle:** the map. The route is a green line, the shortest
  loop of about the same length is a dashed grey line, the planner's warnings sit under the
  map, and two background heat layers come from Supabase:
  - crash hotspots (orange): crashes where a pedestrian or cyclist was injured or killed,
    from `crashes` (~26,300 of ~164,600 rows, last 2 years);
  - dark streets (blue): 311 streetlight complaints, from `streetlight_complaints`
    (~70,500 rows), shown when the planned hour is after sunset;
  - violent-crime reports (plum): NYPD complaints from `crime_complaints`, off unless turned
    on in the layers menu (they partly measure policing; see the Data limits box).
- **Right:** the route risk score (0–100), a bar per layer (crashes, dark streets, reported crime),
  "Why this route", the comparison with the shortest loop, and the "Data limits" box.

Colours (guide Step 27): header `#141A1F`, route `#0B7A55`, crashes `#E8590C`,
night `#364FC7`, errors `#C92A2A`.

**Light and dark mode.** The page follows each device's own light or dark setting
(`prefers-color-scheme`) and switches live when that changes, until someone presses the
**Dark mode** button on the map. From then on their choice wins and the browser remembers it
(`localStorage`, key `rtb-theme`; clear the site's data to follow the device again). Light
mode shows OpenStreetMap's standard tiles in full colour. `app.js` sets `data-theme="dark"` on `<html>`; the
colours live in CSS variables at the top of `style.css`, and dark mode only overrides those.
The map turns dark with a CSS filter on each of the same tiles, and the route lines switch colour in
`ui.js`. (CARTO's "Voyager" tiles were tried first; they now need an API key.)

**On a phone** (screens up to 960 px wide; `mobile.js` and the "Phones" part of `style.css`).
Runners use this in one hand while moving, so the map fills the screen:

- The request form and the route details are sheets that slide up from the bottom. Tap
  **Close**, or the map, to put one away.
- A bar along the bottom shows the route in one line ("4.6 km · 28 min · risk 15") with
  **Details** and **Edit** buttons. Before the first route it has one button, **Plan a route**.
- Pressing **Find my route** puts the form away at once, so the map shows, with a spinner
  and "Finding a safer route…" over it. When the route arrives the map fits tightly to the
  route alone (clear of the banner at the top and the buttons at the bottom) and the bar
  shows the summary. If the planner answers with an error, the form comes back with the
  message.
- The page itself never moves: it is fixed to the screen, a pinch or double tap off the map
  does nothing, and if an iPhone slides the page anyway (the keyboard), it is put back.
- Opening the layers menu hides the Dark mode button and the Follow me readout, which share
  its corner, until it closes.
- **Follow me** is a large button by the thumb, and its readout runs across the top of the map.
- The legend starts as a small **Legend** button so it doesn't cover the route. Loading errors
  still show.
- Buttons and boxes are at least 44 px tall, and text boxes use 16 px text so iPhones don't
  zoom in when one is tapped.

**Download GPX** (`gpx.js`, under each route in the details panel) saves the route on screen,
or the route option picked, as a GPX file, written in the browser: nothing is sent anywhere.
Where the browser can share files (phones), **Send to an app** opens the share sheet instead.
A short note says how to use it in Strava (import into routes on strava.com), Runna (a public
Strava route, then *Add Route*), Garmin Connect, Komoot or Suunto. The route API's
`GET /route.gpx` writes the same file for the chatbot connector.

**Use my location** (next to Start address, `ui.js`) fills the box with the address nearest
the runner. The planner takes a start as an address, so the position goes to NYC's own
address service (GeoSearch, by NYC Planning Labs, the one the planner already uses) and
nowhere else. It needs `https://` and works in the five boroughs only.

**A planner message the page rewords.** The planner answers some long loops with "That start
point is more than 300 m from any loaded street" although the start is fine (12 and 13 km
from BMCC; 11 km works). `ui.js` shows "The planner couldn't build a 13 km loop from this
start. Try a shorter distance…" instead. The cause is in `rtb/`.

`ui.js` tells `mobile.js` what the planner is doing with three events on `document`:
`rtb:planning`, `rtb:route` (the plan is in `event.detail`) and `rtb:plan-failed`.

**SOS** (`sos.js`). A small red button, always in view, also during Follow me: bottom right
of the map on a wide screen, in the top bar on a phone (no sheet covers it there). It
opens a sheet asking "Call 911?" with a big **Call 911** link (`tel:911`) and **Cancel**.

- The page never dials by itself: the call starts only when the runner taps the link, and
  the phone asks once more. Keyboard focus starts on Cancel.
- Under the buttons it shows the runner's coordinates and nearest address (NYC GeoSearch), to
  read to the dispatcher. That shows by itself only when location is already allowed (or
  Follow me is running); otherwise there is a **Show my location** button, so opening the
  sheet never makes the browser ask.
- `sos.js` builds its own button and sheet; `map.html` only has the script tag.
- When testing, check the link's `href`; never tap it.

**Follow me** (`follow.js`). The button on the map shows the runner's live position as a blue
dot and keeps the map centred on it, using `navigator.geolocation.watchPosition`.

- It needs a secure page: `https://` (the Railway site) or `localhost`. On a phone, allow
  location when the browser asks; on iPhone, Location Services must also be on for the browser.
- With a route on screen it says how far along it you are ("On your route: 2.0 km of 4.6 km"),
  or how far from it. Within 35 m counts as on the route, since phone GPS drifts between
  tall buildings.
- Drag the map to look around: the button becomes **Re-center**. Press **Following · stop** to
  turn it off.
- The dot has a see-through cone showing which way the phone faces, from the phone's compass
  (`DeviceOrientationEvent`): `webkitCompassHeading` on iPhone, `deviceorientationabsolute`
  on Android. iPhones ask the runner to allow "Motion & Orientation" when Follow me is
  tapped. Without a compass, the cone uses the direction of travel from GPS while moving.
- The route's start and finish is a green pin labelled "Start".
- While following, the page asks the phone to keep its screen on (where the browser allows it).
- The position stays in the browser. Nothing is sent to the route API or to Supabase.

**Routes come from Luigi's route API** (`rtb/api.py` on the `luigui/routing-ai` branch,
documented in his `docs/routing-and-ai.md`). The page calls `POST /plan` on
`http://localhost:8001/plan` unless `config.js` sets another `planUrl`.

## Run it

1. Start the route API from Luigi's branch (it needs `DATABASE_URL` in its `.env`):

   ```bash
   git switch luigui/routing-ai   # or a worktree of it
   pip install -r requirements.txt
   uvicorn rtb.api:app --port 8001
   ```

2. Copy `config.example.js` to `config.js` in this folder, then fill in:
   - **Project URL**: in the Supabase dashboard, click **Connect** at the top of the project.
   - **Key**: **Settings → API Keys**, then use the **publishable** key
     (`sb_publishable_...`) or the legacy **anon** key (starts with `eyJ`).
   - **planUrl**: the route API, `http://localhost:8001/plan` (also the default when empty).

   `config.js` is git-ignored. Never use the secret / `service_role` key or the database
   password here.
3. Serve this folder and open <http://localhost:8000>:

   ```bash
   cd frontend
   python3 -m http.server 8000
   ```

Routes work even without `config.js` (only the heat layers need Supabase), and the heat
layers fail on their own without stopping the routes, for example with "permission denied".

### Link to a view

The site's root (`index.html`) is the front page; the map is `map.html`. A root link with
settings (`/?lat=...`, `/?ask=...&go`) is forwarded to `map.html`, so older links still open the map.

Optional URL settings, for example:

- `map.html?km=10&go`: pick 10 km and plan a route right away (an old `?mode=night` link
  still plans for a dark hour, 9 PM, and the slider follows)
- `map.html?ask=5k%20from%20Prospect%20Park%20tonight&go`: plan from a plain-English request
- `map.html?lat=40.718&lng=-74.012&z=15`: start zoomed in on BMCC
- `map.html?show=lights` or `?show=crashes,lights`: which heat layers start switched on
  (overrides the planned hour)

## The /plan API

`plan.js` POSTs to `planUrl` (default `http://localhost:8001/plan`), implemented by
`plan_for_app` in Luigi's `rtb/planner.py`. His `GET /plan` still returns a fuller debugging
shape; the page doesn't use it.

**Request:** `POST {planUrl}` with JSON:

```json
{
  "text": "A 5K loop from Washington Square Park tonight",
  "start": { "address": "BMCC (199 Chambers St)" },
  "distance_km": 5,
  "mode": "night",
  "preferences": { "avoid_busy_roads": false, "prefer_parks": true, "end_at_track": false }
}
```

- `text` is the "Ask in plain English" box, or `null`. What it says (start, distance, time,
  preferences) wins; the form fills in the rest.
- `mode` is `"day"` or `"night"`. It only matters without an `hour` (an old `?mode=night`
  link): night in daytime plans for 9 PM; the time used comes back in `request.time`.
- `hour` (0–23, optional) is the time slider: plan for that hour today, with day or after dark
  set by the real sunset instead of `mode`. The page always sends it, and the slider follows
  `request.time`. Without an hour the planner rounds now to the nearest hour
  (9:57 PM plans for 10 PM). A time typed in the text box wins over both.
- Changing the mode or distance on a route already shown sends the form again with `text: null`.
- `end` (optional) is `{ "address": "..." }` from the "Select an end point" box, or `null` for a
  loop. With an end, the route runs one way from start to end and `distance_km` is not used
  (the two places set the length). Words that name an end ("from A to B", "end at B", "finish
  at B") win; words that ask for a loop ("5k loop") plan one; otherwise `end` decides, so plain
  English alone plans a loop and old text in the box doesn't drop a typed end. An end
  must be 150 m to about 10 km (straight line) from the start, on streets that connect to it
  (not across the water yet); otherwise the answer is `422` with an `error` saying why.

**Response:** `200` with JSON:

```json
{
  "request": {
    "text": null,
    "start": { "address": "BMCC (199 Chambers St)", "lat": 40.718, "lng": -74.0119 },
    "end": null,
    "distance_km": 5.0,
    "mode": "day",
    "time": "2026-12-04T16:00:52-05:00",
    "preferences": { "avoid_busy_roads": false, "prefer_parks": false, "end_at_track": false }
  },
  "route": {
    "coordinates": [[40.71795, -74.01192], [40.71781, -74.01153]],
    "length_m": 4592,
    "minutes": 28,
    "risk": {
      "score": 15,
      "layers": {
        "crash":    { "value": 0.2,  "count": 2 },
        "lighting": { "value": 0.81, "count": 19 },
        "crime":    { "value": 0.33, "count": 4 },
        "heat": null
      },
      "counted": ["crash", "lighting", "crime"],
      "weights": { "crash": 1.0, "lighting": 1.0, "crime": 0.5, "park_bonus": -0.1 },
      "crime_severity": { "MURDER & NON-NEGL. MANSLAUGHTER": 3.0, "ROBBERY": 1.0, "...": "..." }
    },
    "crashes_passed": 2,
    "streetlight_complaints_passed": 19,
    "main_streets": ["Chambers Street", "Tribeca Bridge", "Hudson River Park Esplanade"]
  },
  "shortest": { "same fields as route": "..." },
  "alternatives": [{ "same fields as route": "..." }],
  "comparison": { "crashes_avoided": 19, "extra_m": -403, "score_difference": 38 },
  "explanation": "This 4.6 km loop from BMCC (199 Chambers St) ...",
  "warnings": []
}
```

- `request` is what was planned; the form updates to match it.
- `coordinates` are `[lat, lng]` pairs: the green line. `shortest.coordinates` is the grey
  dashed line.
- `risk.score` (0–100) and each layer's `value` (0–1) rank the route's streets, per meter,
  against the streets loaded around the start (guide Step 12): 0 = fewest reported problems.
  `heat` is always `null` (no heat data; the page doesn't show it). Layers the mode doesn't use are greyed out.
- `crashes_passed` / `count`: crashes that hurt a pedestrian or cyclist (and 311 streetlight
  complaints, and violent-crime reports) on the streets the loop uses, each street counted once.
  The page divides the crime count by the loop's length for "reports per km".
- `weights`: how much each layer counted for this plan (`MODES` in `rtb/risk.py`: crime is
  x0.25 in daytime and x0.5 after dark; `crime` is `null` where no crime data is loaded,
  `park_bonus` is doubled with Prefer parks; after dark it is 0, since car-free paths empty out at
  night, unless the runner ticks Prefer parks (−0.1)). The "How this route is weighted" section shows them, so the page never
  repeats numbers that live in `risk.py`. `crime_severity` is how much each NYPD offense counts
  (`CRIME_SEVERITY`), shown under "How reported crime counts".
- `explanation` fills "Why this route"; `warnings` go in the strip under the map.
- `alternatives`: up to 2 more loops, same fields as `route`, lowest risk first. Each shares
  at most half its blocks with `route` and with the other alternatives (a sidewalk counts as
  its street), so it is a different run, not the same loop with one turn changed. `[]` when no
  other loop qualifies; an older API without the field works too. The page draws them as
  faded lines and lists them under "Routes to choose from" as Route 2 and 3; picking one makes
  it the route on screen (score, layers, comparison with the shortest loop, Follow me), and
  "Why this route" then says how it compares with Route 1, the top pick.

**Errors:** a non-200 with `{ "error": "..." }`, shown under the button (for example a start
outside the streets the database has loaded so far).

## How the heat layers load

- Each layer loads in **one request**: the `map_points` table holds the layer as one list of
  `[lat, lng]` pairs, the same rows and order as the paged requests below (built by the
  loaders, `build_map_points` in `scripts/common.py`). About 0.5 s per layer. Paging took ~160
  requests per visit and kept Supabase's small database so busy that pages timed out.
- If that list is missing or doesn't add up, the layer falls back to paging: the page asks
  Supabase's built-in web API (PostgREST) for only `latitude` and `longitude`
  of each row, 1,000 rows per request, six requests at a time. Only the layers on screen
  load: the crash layer (~27 requests) at start, the streetlight layer (~71 requests) the
  first time a plan after sunset (or its layers-button entry) turns it on. The crash filter runs in Supabase (`or=(number_of_pedestrians_injured.gt.0,...)`),
  so only those ~26k rows are sent.
- The legend on the map shows loading progress and any error from Supabase. A page that
  times out or gets a server error is tried twice more before the layer gives up. If one
  table fails, the other one, and the routes, still work.
- Heat scale: a spot is fully coloured when the points around it add up to the layer's
  `heatMaxAtCityZoom` (4 for crashes, 8 for streetlights, at zoom 11; tuned by eye on the real
  2-year data). That value halves every 2 zoom levels, so single busy intersections still
  show up when you zoom in.
- `leaflet.heat` 0.2.0 was written for Leaflet 0.7. `app.js` patches it for Leaflet 1.x: the
  zoom animation uses Leaflet 1.x's maths, hidden layers are never redrawn (that used to
  throw inside "zoomend", which stopped "moveend" and left the heat stretched over the
  wrong place), and the map is told when its box changes size.
- Known 311 quirk: complaints filed against "HUDSON RIVER" all sit at one spot in the river.

## If a heat layer says "failed"

- **HTTP 401 / "permission denied"**: the anon role can't read the table. Read access
  (row-level security, `SELECT` for `anon` and a read-only policy) comes from the shared
  loaders on `main`, because they rebuild their tables and would wipe anything granted by
  hand. Don't grant it in the dashboard; ask whoever runs the loaders.
- **HTTP 404**: the table isn't exposed through the API, or its name is different.
