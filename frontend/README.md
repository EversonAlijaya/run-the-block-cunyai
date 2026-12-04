# NYC heatmap

A one-page Leaflet map that shows `crashes` and `streetlight_complaints` (last 12 months) from Supabase
as two heat layers (crashes on by default; switch layers with the control at the top right).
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
  of each row, 1,000 rows per request, six requests at a time. That is about 120 requests
  for both tables (~81k crashes, ~39k complaints).
- The panel shows loading progress, and any error from Supabase. If one table fails, the
  other one still loads.
- Heat scale: a spot is fully coloured when the points around it add up to the layer's
  `heatMaxAtCityZoom` (8 for crashes, 4 for streetlights, at zoom 11). That value halves every
  2 zoom levels, so single busy intersections still show up when you zoom in. Lower values
  turn all of NYC solid red.
- The OpenStreetMap basemap is shown in grayscale so the heat colours stand out.
- Known 311 quirk: complaints filed against "HUDSON RIVER" all sit at one spot in the river.

## If a layer says "failed"

- **HTTP 401 / "permission denied"**: the anon role can't read the table. Someone has to
  grant read access in Supabase (a `SELECT` grant, plus a read policy if row-level security
  is turned on).
- **HTTP 404**: the table isn't exposed through the API, or its name is different.
