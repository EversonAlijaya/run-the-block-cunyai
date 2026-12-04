# Run the Block: app layout

The app page from Part 6 of the build guide (Steps 24 to 27), as plain HTML, CSS and
JavaScript around a Leaflet map. No build step and no npm: Leaflet and the `leaflet.heat`
plugin load from unpkg.

- **Top:** Daytime / After dark / Heat advisory buttons.
- **Left:** "Ask in plain English", start address, distance (3K / 5K / 10K / other),
  preferences, and **Find my route**.
- **Middle:** the map. The route is a green line, the shortest loop of about the same length
  is a dashed grey line, and two background heat layers come from Supabase:
  - crash hotspots (orange): crashes where a pedestrian or cyclist was injured or killed,
    from `crashes` (~26,300 of ~164,600 rows, last 2 years);
  - dark streets (blue): 311 streetlight complaints, from `streetlight_complaints`
    (~70,500 rows), shown in After dark mode.
- **Right:** the route risk score, a bar per layer, "Why this route", the comparison with the
  shortest loop, and the "Data limits" box.

Colours (guide Step 27): header `#141A1F`, route `#0B7A55`, crashes `#E8590C`,
night `#364FC7`, heat `#C92A2A`.

**Routes are demo data for now.** `fake_plans.js` holds saved example loops from BMCC
(3, 5 and 10 km in each mode). They follow real OpenStreetMap streets and are scored with
public NYC Open Data crash and 311 points, but they are not the team's route planner. The
page says "Demo route" whenever it shows one. Once Luigi's `/plan` runs, set `planUrl` in
`config.js` and the page uses it instead: nothing else changes.

## Run it

1. Copy `config.example.js` to `config.js` in this folder, then fill in:
   - **Project URL**: in the Supabase dashboard, click **Connect** at the top of the project.
   - **Key**: **Settings → API Keys**, then use the **publishable** key
     (`sb_publishable_...`) or the legacy **anon** key (starts with `eyJ`).
   - **planUrl** (optional): the route planner's `/plan` address. Empty = demo routes.

   `config.js` is git-ignored. Never use the secret / `service_role` key or the database
   password here.
2. Serve the folder (opening `index.html` straight from disk can block the requests):

   ```bash
   cd frontend
   python3 -m http.server 8000
   ```

3. Open <http://localhost:8000>.

The demo routes work even without `config.js`; only the heat layers need Supabase.

### Link to a view

Optional URL settings, for example:

- `index.html?mode=night&km=10&go`: pick After dark and 10 km, and plan a route right away
- `index.html?lat=40.718&lng=-74.012&z=15`: start zoomed in on BMCC
- `index.html?show=lights` or `?show=crashes,lights`: which heat layers start switched on
  (overrides the mode buttons)

## The /plan API

What `plan.js` sends and expects back, so the real planner can drop in.
Field names follow the guide: `make_loop` (Step 18), `route_summary` (Step 19),
`parse_request` (Step 22) and `explain_route` (Step 23).

**Request:** `POST {planUrl}` with JSON:

```json
{
  "text": "A 5K loop from BMCC tonight, through parks if possible",
  "start": { "address": "199 Chambers St (BMCC)" },
  "distance_km": 5,
  "mode": "night",
  "preferences": { "avoid_busy_roads": true, "prefer_parks": false, "end_at_track": false }
}
```

- `text` is the "Ask in plain English" box, or `null`. When present, the planner reads it with
  `parse_request` and its answers win over the form fields.
- `mode` is `"day"`, `"night"` or `"heat"` (the weights in guide Step 16).
- Changing the mode or distance on a route already shown sends a new request with `text: null`.

**Response:** `200` with JSON:

```json
{
  "request": {
    "start": { "address": "199 Chambers St, New York, NY", "lat": 40.718, "lng": -74.0119 },
    "distance_km": 5,
    "mode": "night",
    "preferences": { "avoid_busy_roads": true, "prefer_parks": true, "end_at_track": false }
  },
  "route": {
    "coordinates": [[40.71795, -74.01192], [40.71781, -74.01153]],
    "length_m": 5132,
    "minutes": 31,
    "risk": {
      "score": 18,
      "layers": {
        "crash":    { "value": 0.12, "count": 0 },
        "lighting": { "value": 0.31, "count": 9 },
        "heat": null
      }
    },
    "crashes_passed": 0,
    "streetlight_complaints_passed": 9,
    "main_streets": ["East River Esplanade", "South Street"]
  },
  "shortest": { "same fields as route": "..." },
  "comparison": { "crashes_avoided": 10, "extra_m": 120, "score_difference": 25 },
  "explanation": "This 5.1 km loop mostly follows East River Esplanade, South Street. ...",
  "warnings": []
}
```

- `request` echoes what was actually planned: the geocoded start (with `lat`/`lng`) and the
  distance, mode and preferences after reading `text`. The form updates to match it.
- `coordinates` are `[lat, lng]` pairs, start to finish.
- `risk.score` is 0 to 100: lower means fewer reported problems. Each `layers` entry has a
  `value` from 0 to 1 (guide Step 12) and a `count` of reported points along the route.
  Send `null` for a layer that isn't built yet (heat, for now).
- `shortest` is the plain shortest loop of about the same length, for the comparison. It may
  be `null`.
- `explanation` is the "Why this route" text (Gemini, or the template fallback). It must say
  "fewer reported crashes", never "safe".
- `warnings` are short notes shown under the button.

**Errors:** any non-200 with `{ "error": "That address isn't in New York City." }`. The page
shows the message under the button. If the planner runs on another port, it has to allow
CORS from the page's address.

## How the heat layers load

- The page asks Supabase's built-in web API (PostgREST) for only `latitude` and `longitude`
  of each row, 1,000 rows per request, six requests at a time: about 98 requests for both
  layers. The crash filter runs in Supabase (`or=(number_of_pedestrians_injured.gt.0,...)`),
  so only those ~26k rows are sent.
- The legend on the map shows loading progress and any error from Supabase. If one table
  fails, the other one, and the routes, still work.
- Heat scale: a spot is fully coloured when the points around it add up to the layer's
  `heatMaxAtCityZoom` (4 for crashes, 8 for streetlights, at zoom 11; tuned by eye on the real
  2-year data). That value halves every 2 zoom levels, so single busy intersections still
  show up when you zoom in.
- The OpenStreetMap basemap is shown in grayscale so the route and heat colours stand out.
- Known 311 quirk: complaints filed against "HUDSON RIVER" all sit at one spot in the river.

## If a heat layer says "failed"

- **HTTP 401 / "permission denied"**: the anon role can't read the table yet. Read access
  (row-level security, `SELECT` for `anon` and a read-only policy) is being added to the
  shared loaders on `main`, because they rebuild their tables and would wipe anything granted
  by hand. Don't grant it in the dashboard.
- **HTTP 404**: the table isn't exposed through the API, or its name is different.
