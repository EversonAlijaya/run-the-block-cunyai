# NYC heatmap

A one-page Leaflet map that shows two heat layers from Supabase, all of NYC over the last
2 years (switch layers with the control at the top right):

- **Crashes that hurt a pedestrian or cyclist** (on by default), from `crashes`: only crashes
  where a pedestrian or cyclist was injured or killed (~26,300 of ~164,600 rows).
- **Streetlight complaints**, from `streetlight_complaints` (~70,500 rows).

Both tables are loaded by the shared loaders on `main` (`scripts/load_crashes.py`,
`scripts/load_streetlights.py`).
No build step and no npm: plain HTML, CSS and JavaScript, with Leaflet and the
`leaflet.heat` plugin loaded from unpkg.

## Run it

1. Copy `config.example.js` to `config.js` in this folder, then fill in:
   - **Project URL**: in the Supabase dashboard, click **Connect** at the top of the project.
   - **Key**: **Settings → API Keys**, then use the **publishable** key
     (`sb_publishable_...`) or the legacy **anon** key (starts with `eyJ`).

   `config.js` is git-ignored. Never use the secret / `service_role` key or the database
   password here.
2. Serve the folder (opening `index.html` straight from disk can block the requests):

   ```bash
   cd frontend
   python3 -m http.server 8000
   ```

3. Open <http://localhost:8000>.

### Link to a view

Optional URL settings, for example:

- `index.html?lat=40.718&lng=-74.012&z=15`: start zoomed in on BMCC
- `index.html?show=lights` or `?show=crashes,lights`: which layers start switched on

## How it works

- The page asks Supabase's built-in web API (PostgREST) for only `latitude` and `longitude`
  of each row, 1,000 rows per request, six requests at a time: about 98 requests for both
  layers. The crash filter runs in Supabase (`or=(number_of_pedestrians_injured.gt.0,...)`),
  so only those ~26k rows are sent.
- The panel shows loading progress, and any error from Supabase. If one table fails, the
  other one still loads.
- Heat scale: a spot is fully coloured when the points around it add up to the layer's
  `heatMaxAtCityZoom` (4 for crashes, 8 for streetlights, at zoom 11; tuned by eye on the real
  2-year data). That value halves every 2 zoom levels, so single busy intersections still
  show up when you zoom in. Lower values make whole boroughs one solid colour.
- The OpenStreetMap basemap is shown in grayscale so the heat colours stand out.
- Known 311 quirk: complaints filed against "HUDSON RIVER" all sit at one spot in the river.

## If a layer says "failed"

- **HTTP 401 / "permission denied"**: the anon role can't read the table yet. Read access
  (row-level security, `SELECT` for `anon` and a read-only policy) is being added to the
  shared loaders on `main`, because they rebuild their tables and would wipe anything granted
  by hand. Don't grant it in the dashboard.
- **HTTP 404**: the table isn't exposed through the API, or its name is different.
