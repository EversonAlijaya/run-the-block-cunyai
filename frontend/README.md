# Run the Block: app layout

The app page from Part 6 of the build guide (Steps 24 to 27), as plain HTML, CSS and
JavaScript around a Leaflet map. No build step and no npm: Leaflet and the `leaflet.heat`
plugin load from unpkg.

- **Top:** Daytime / After dark / Heat advisory buttons.
- **Left:** "Ask in plain English", start address, distance (3K / 5K / 10K / other),
  preferences, and **Find my route**.
- **Middle:** the map. The route is a green line (or coloured by block risk), the shortest
  loop of about the same length is a dashed grey line, the planner's warnings sit under the
  map, and two background heat layers come from Supabase:
  - crash hotspots (orange): crashes where a pedestrian or cyclist was injured or killed,
    from `crashes` (~26,300 of ~164,600 rows, last 2 years);
  - dark streets (blue): 311 streetlight complaints, from `streetlight_complaints`
    (~70,500 rows), shown in After dark mode.
- **Right:** how much lower the risk is than the shortest loop, bars comparing the two loops
  (average block risk, crash hotspots, people hurt nearby at this hour), "Why this route",
  the comparison table, and the "Data limits" box.

Colours (guide Step 27): header `#141A1F`, route `#0B7A55`, crashes `#E8590C`,
night `#364FC7`, heat `#C92A2A`.

**Routes come from Luigi's route API** (`rtb/api.py` on the `luigui/routing-ai` branch,
documented in his `docs/routing-and-ai.md`). The page calls `GET /plan` on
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
   - **planUrl** (optional): the route API's `/plan` address. Empty = `http://localhost:8001/plan`.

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

Optional URL settings, for example:

- `index.html?mode=dark&km=10&go`: pick After dark and 10 km, and plan a route right away
- `index.html?ask=5k%20from%20Prospect%20Park%20tonight&go`: plan from a plain-English request
- `index.html?lat=40.718&lng=-74.012&z=15`: start zoomed in on BMCC
- `index.html?show=lights` or `?show=crashes,lights`: which heat layers start switched on
  (overrides the mode buttons)

## How the page uses the route API

`plan.js` sends `GET {planUrl}?…` with only the values that are set:

| Parameter | From |
|---|---|
| `text` | The "Ask in plain English" box. With no text, `loop from <start address>` so the API looks the address up |
| `lat`, `lon` | A start picked by clicking the map, or the start of the route on screen when the address box hasn't changed |
| `km`, `mode` (`day` / `dark` / `heat`) | The distance and mode buttons, only when the plain-English box is empty: values in the query win over the text |
| `avoid_busy`, `prefer_parks` | The preference boxes (with text: only sent when ticked) |

Changing the mode or distance on a route already shown asks again with the same start.

What the page does with the answer:

| Key | Where it goes |
|---|---|
| `request` | The form updates to what was understood (mode, km, preferences, start name) |
| `route.coords` | The green line (`#0B7A55`). `route.geojson` colours it by block risk when "Color route by block risk" is ticked (green below a typical block, amber 1–2×, orange 2× and up) |
| `plain_route.coords` | The grey dashed line, and the "Shortest" side of the comparisons |
| `facts` | The right panel: `risk_reduction_pct` as the big number, distance and minutes, main streets, park km, tracks passed, hotspots passed and avoided, people hurt nearby at this hour, avoided streets, `data_note` in the Data limits box |
| `route.mean_risk` | "Average block risk" (1.0 = a typical block nearby) |
| `explanation` | The "Why this route" box |
| `warnings` | The strip under the map |

Errors (`{"detail": ...}` from the API, or no answer at all) show under the button.
The API doesn't split risk into crash vs. streetlight parts, so the panel compares this route
with the shortest loop on each measure instead of showing a bar per layer.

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

- **HTTP 401 / "permission denied"**: the anon role can't read the table. Read access
  (row-level security, `SELECT` for `anon` and a read-only policy) comes from the shared
  loaders on `main`, because they rebuild their tables and would wipe anything granted by
  hand. Don't grant it in the dashboard; ask whoever runs the loaders.
- **HTTP 404**: the table isn't exposed through the API, or its name is different.
