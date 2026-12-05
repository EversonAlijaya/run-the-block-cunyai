// The map, plus two background heat layers read straight from Supabase: crashes that hurt
// a pedestrian or cyclist, and 311 streetlight complaints. Routes are drawn by ui.js.
//
// Supabase puts a web API (PostgREST) in front of every table. We ask it for just the
// latitude and longitude of each row, a page at a time, and draw them as heat layers.

const LAYERS = [
  {
    key: "crashes",
    table: "crashes",        // loaded by scripts/load_crashes.py (all of NYC, 2 years)
    orderBy: "collision_id", // the primary key: a stable order, so pages never overlap
    // Only crashes that injured or killed a pedestrian or cyclist: the ones that matter for
    // runners, and about 26k rows instead of ~165k, so the map loads much faster.
    // Keep in step with INJURY_FILTER in scripts/common.py, which builds the stored list.
    filters: {
      or: "(number_of_pedestrians_injured.gt.0,number_of_pedestrians_killed.gt.0," +
          "number_of_cyclist_injured.gt.0,number_of_cyclist_killed.gt.0)",
    },
    label: "Crash hotspots (pedestrian or cyclist hurt)",
    statusId: "status-crashes",
    visible: true,
    heatMaxAtCityZoom: 4, // see "Heat colouring" below
    // Pale to crash orange (#E8590C, the guide's colour) as crashes pile up.
    gradient: { 0.2: "#fff4e6", 0.4: "#ffd8a8", 0.6: "#ffa94d", 0.8: "#fd7e14", 1.0: "#E8590C" },
  },
  {
    key: "lights",
    table: "streetlight_complaints", // loaded by scripts/load_streetlights.py (all of NYC, 2 years)
    orderBy: "unique_key",
    filters: {},
    label: "Dark streets (streetlight complaints)",
    statusId: "status-lights",
    visible: false,
    heatMaxAtCityZoom: 8, // ~2.7x as many points as the crash layer, so a higher scale
    // Pale to night blue (#364FC7, the guide's colour).
    gradient: { 0.2: "#edf2ff", 0.4: "#bac8ff", 0.6: "#748ffc", 0.8: "#4c6ef5", 1.0: "#364FC7" },
    hiddenStatus: "shows for hours after sunset",
  },
  {
    key: "crime",
    table: "crime_complaints", // loaded by scripts/load_crime.py (violent crime outdoors, 2 years)
    orderBy: "complaint_id",
    filters: {},
    label: "Violent-crime reports (NYPD)",
    statusId: "status-crime",
    // Off unless turned on in the layers menu: a crime map paints whole neighborhoods, and
    // these reports partly measure where police patrol (see Data limits on the page).
    visible: false,
    heatMaxAtCityZoom: 6,
    // Pale to plum (#862E9C).
    gradient: { 0.2: "#f8f0fc", 0.4: "#eebefa", 0.6: "#da77f2", 0.8: "#ae3ec9", 1.0: "#862E9C" },
    hiddenStatus: "turn on in the layers menu",
  },
];

const PAGE_SIZE = 1000;     // Supabase's default maximum rows per request
const PARALLEL_REQUESTS = 6;
const NYC_CENTER = [40.7128, -73.95];

// Heat colouring. A spot reaches the hottest colour when the points near it add up to the
// layer's `max`. Tuned by eye on the real data: each layer's heatMaxAtCityZoom (zoom 11)
// makes only real hotspots fully coloured (lower, and all of NYC turns solid red), and it
// halves every 2 zoom levels so single busy intersections still show up when zoomed in.
const HEAT_MIN_OPACITY = 0.05;

function heatMaxFor(zoom, maxAtCityZoom) {
  return maxAtCityZoom / Math.pow(2, (zoom - 11) / 2);
}

// Glow size. Each point's glow is a fixed number of pixels, so zoomed out, thousands of glows
// overlapped into one cloud over whole boroughs. Below street zoom the glow shrinks (halving
// every 2 zoom levels, like the map's scale), so only the densest spots still add up to colour.
const HEAT_RADIUS = 10, HEAT_BLUR = 14, HEAT_FULL_SIZE_ZOOM = 14, HEAT_SCALE_POWER = 1.5, HEAT_MAX_CUTOFF = 0.3, HEAT_HAZE = 0.35;
function heatStyleFor(zoom, maxAtCityZoom) {
  const scale = Math.min(1, Math.max(0.3, Math.pow(2, (zoom - HEAT_FULL_SIZE_ZOOM) / 2)));
  return {
    // A smaller glow overlaps fewer neighbours, so the colour scale drops with its area:
    // dense spots still reach full colour, thin ones stay faint.
    max: heatMaxFor(zoom, maxAtCityZoom) * Math.pow(scale, HEAT_SCALE_POWER),
    radius: Math.max(3, HEAT_RADIUS * scale),
    blur: Math.max(4, HEAT_BLUR * scale),
    // Zoomed out, the haze of thin areas is drawn much fainter (HEAT_HAZE of its strength), so
    // the eye goes to the densest spots. 0 (draw everything as is) from street zoom on.
    cutoff: HEAT_MAX_CUTOFF * (1 - scale) / 0.7,
  };
}

// ---------- Map ----------
// Optional starting view from the URL, e.g. index.html?lat=40.718&lng=-74.012&z=15
const urlParams = new URLSearchParams(window.location.search);
const startLat = Number(urlParams.get("lat")), startLng = Number(urlParams.get("lng"));
const startZoom = Number(urlParams.get("z"));
// Optional layers to show at start, e.g. ?show=lights or ?show=crashes,lights. Without it,
// the planned hour decides (ui.js): after sunset also shows the streetlight layer.
const showFromUrl = urlParams.has("show") ? urlParams.get("show").split(",") : null;
if (showFromUrl) LAYERS.forEach((layer) => { layer.visible = showFromUrl.includes(layer.key); });

const map = L.map("map", { preferCanvas: true }).setView(
  urlParams.has("lat") && urlParams.has("lng") && Number.isFinite(startLat) && Number.isFinite(startLng)
    ? [startLat, startLng] : NYC_CENTER,
  Number.isFinite(startZoom) && startZoom >= 10 && startZoom <= 19 ? startZoom : 11);

// OpenStreetMap's own standard tiles, in full colour: a colourful light street map, free for
// light use like this, no key needed. (CARTO's "Voyager" style now needs an API key.)
// In dark mode the same tiles are recoloured like Google Maps at night (darkmap.js).
const basemap = new RtbBasemap("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  className: "basemap",
  attribution:
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · ' +
    'Data: <a href="https://opendata.cityofnewyork.us/">NYC Open Data</a>',
}).addTo(map);

// ---------- Light and dark mode ----------
// The page follows the device's own light or dark setting (prefers-color-scheme), live, until
// the runner presses the "Dark mode" button on the map. From then on their choice wins, and
// the browser remembers it (localStorage). The colours are in style.css, under data-theme="dark".
const THEME_KEY = "rtb-theme";
const deviceDark = window.matchMedia("(prefers-color-scheme: dark)");
const themeListeners = [];
function savedTheme() { // "dark", "light", or null when the runner hasn't chosen
  try {
    const saved = localStorage.getItem(THEME_KEY);
    return saved === "dark" || saved === "light" ? saved : null;
  } catch (_) { return null; } // private mode
}
function applyTheme(dark) {
  const changed = dark !== theme.isDark();
  if (dark) document.documentElement.dataset.theme = "dark";
  else delete document.documentElement.dataset.theme;
  const button = document.getElementById("theme-toggle");
  button.textContent = dark ? "Light mode" : "Dark mode";
  button.setAttribute("aria-pressed", String(dark));
  document.querySelector('meta[name="theme-color"]').content = dark ? "#0b0f12" : "#141A1F";
  if (changed) themeListeners.forEach((listener) => listener(dark));
}
const theme = {
  isDark: () => document.documentElement.dataset.theme === "dark",
  onChange: (listener) => { themeListeners.push(listener); },
  // The runner's own choice: remembered, and no longer follows the device.
  set(dark) {
    try { localStorage.setItem(THEME_KEY, dark ? "dark" : "light"); } catch (_) { /* private mode */ }
    applyTheme(dark);
  },
};
document.getElementById("theme-toggle").addEventListener("click", () => theme.set(!theme.isDark()));
// The device changed (sunset schedule, system setting): follow it, unless the runner chose.
deviceDark.addEventListener("change", (event) => { if (!savedTheme()) applyTheme(event.matches); });
applyTheme(savedTheme() ? savedTheme() === "dark" : deviceDark.matches);
theme.onChange(() => basemap.redraw()); // light tiles as they are, dark ones recoloured

const layersControl = L.control.layers(null, null, { collapsed: true }).addTo(map);
// Opens on a click, not on hover; a second click on the button closes it (so does a click on
// the map, Leaflet's own). Hover opened it whenever the mouse passed the corner.
{
  const box = layersControl.getContainer();
  L.DomEvent.off(box, { mouseenter: layersControl._expandSafely, mouseleave: layersControl.collapse }, layersControl);
  box.addEventListener("click", (event) => {
    const open = box.classList.contains("leaflet-control-layers-expanded");
    if (open && event.target.closest(".leaflet-control-layers-toggle")) {
      event.preventDefault();
      event.stopPropagation(); // before Leaflet's own handler on the button opens it again
      layersControl.collapse();
    }
  }, true);
}

// Tell Leaflet when the map box changes size without the window resizing (the warning bar
// under the map, the phone layout). Otherwise the heat layer stays at the old size, cut off.
if (window.ResizeObserver) {
  new ResizeObserver(() => map.invalidateSize({ debounceMoveend: true }))
    .observe(document.getElementById("map"));
}

// ---------- Heat layers ----------
// leaflet.heat 0.2.0 was written for Leaflet 0.7. Two fixes keep the heat on the streets
// while the map zooms, using Leaflet 1.x's own maths for a layer that covers the map (as in
// L.ImageOverlay):
// 1. Animated zoom (mouse wheel, +/- buttons, double tap): Leaflet 1.x scales from the
//    top-left corner, so the canvas is moved and scaled from the area it was last drawn for.
// 2. Pinch zoom on phones, and flyTo: Leaflet sends no "zoomanim" for these, only a "zoom"
//    event on every frame, so the heat stood still while the streets grew. Each frame now
//    moves and scales the canvas the same way.
// The scale is always measured from the zoom the heat was last drawn at: during a pinch the
// map's own zoom has already moved on.
L.HeatLayer.include({
  // Same as leaflet.heat's, minus its 0.7-style "transform-origin: 50% 50%": Leaflet 1.x
  // scales from the top-left corner (transform-origin: 0 0, from leaflet.css).
  _initCanvas() {
    const canvas = (this._canvas = L.DomUtil.create("canvas", "leaflet-heatmap-layer leaflet-layer"));
    const size = this._map.getSize();
    canvas.width = size.x;
    canvas.height = size.y;
    const animated = this._map.options.zoomAnimation && L.Browser.any3d;
    L.DomUtil.addClass(canvas, `leaflet-zoom-${animated ? "animated" : "hide"}`);
    canvas.getContext("2d", { willReadFrequently: true }); // simpleheat reads pixels back on every draw
    this._heat = simpleheat(canvas);
    this._updateOptions();
  },
  _animateZoom(e) {
    const map = this._map;
    const bounds = this._drawnBounds || map.getBounds();
    const drawnZoom = this._drawnZoom === undefined ? map.getZoom() : this._drawnZoom;
    const offset = map._latLngBoundsToNewLayerBounds(bounds, e.zoom, e.center).min;
    L.DomUtil.setTransform(this._canvas, offset, map.getZoomScale(e.zoom, drawnZoom));
  },
  _zoomFrame(e) {
    if (this._canvas && e && (e.pinch || e.flyTo)) {
      this._animateZoom({ center: this._map.getCenter(), zoom: this._map.getZoom() });
    }
  },
});
const addHeat = L.HeatLayer.prototype.onAdd;
L.HeatLayer.prototype.onAdd = function (map) {
  addHeat.call(this, map);
  map.on("zoom", this._zoomFrame, this);
};
const removeHeat = L.HeatLayer.prototype.onRemove;
L.HeatLayer.prototype.onRemove = function (map) {
  map.off("zoom", this._zoomFrame, this);
  removeHeat.call(this, map);
};
const resetHeat = L.HeatLayer.prototype._reset;
L.HeatLayer.prototype._reset = function () {
  this._drawnBounds = this._map.getBounds();
  this._drawnZoom = this._map.getZoom();
  resetHeat.call(this);
};
// A redraw already queued when the layer is switched off would find no map: skip it.
const drawHeat = L.HeatLayer.prototype._redraw;
L.HeatLayer.prototype._redraw = function () {
  if (this._heat) this._heat.cutoff = this.options.cutoff || 0; // read by _colorize below
  if (this._map) drawHeat.call(this);
  else this._frame = null;
};

// Pixels fainter than the layer's cutoff are faded to a light haze (see heatStyleFor).
const colorizeHeat = simpleheat.prototype._colorize;
simpleheat.prototype._colorize = function (pixels, gradient) {
  const cut = (this.cutoff || 0) * 255;
  if (cut > 0) for (let i = 3; i < pixels.length; i += 4) if (pixels[i] < cut) pixels[i] *= HEAT_HAZE;
  colorizeHeat.call(this, pixels, gradient);
};

// Once a zoom has finished, draw the heat again for the map as it now is. A zoom that was cut
// short (seen on iPhones) could otherwise leave the heat scaled and shifted off the streets.
map.on("zoomend", () => {
  for (const heat of Object.values(heatLayers)) if (map.hasLayer(heat)) heat._reset();
});

// One heat layer per entry in LAYERS, made now and filled with points when first shown, so
// the page loads only what it shows (the streetlight layer waits for an hour after sunset).
const heatLayers = {};
for (const layer of LAYERS) {
  const heat = L.heatLayer([], {
    ...heatStyleFor(map.getZoom(), layer.heatMaxAtCityZoom),
    maxZoom: 16,
    minOpacity: HEAT_MIN_OPACITY,
    gradient: layer.gradient,
  });
  heatLayers[layer.key] = heat;
  layersControl.addOverlay(heat, layer.label);
}

// A heat layer that is not on the map has no map to draw on: redrawing it throws, and a throw
// inside Leaflet's "zoomend" stopped "moveend", which left the heat stretched after a zoom.
// So only layers on the map are redrawn; the others get the right scale when they are added.
function fitHeatToZoom(layer) {
  const heat = heatLayers[layer.key];
  const style = heatStyleFor(map.getZoom(), layer.heatMaxAtCityZoom);
  if (map.hasLayer(heat)) {
    heat.setOptions(style);
  } else {
    L.setOptions(heat, style);
    if (heat._heat) heat._updateOptions(); // the canvas exists once the layer was shown
  }
}
map.on("zoomend", () => LAYERS.forEach(fitHeatToZoom));

function setPoints(heat, points) {
  if (map.hasLayer(heat)) heat.setLatLngs(points);
  else heat._latlngs = points; // drawn when the layer is added
}

// ui.js switches layers per mode (day or dark, from the planned hour) through setHeatVisible.
function setHeatVisible(key, visible) {
  const layer = LAYERS.find((l) => l.key === key);
  if (!layer || showFromUrl) return; // a ?show= link wins over the planned hour
  layer.visible = visible;
  const heat = heatLayers[key];
  if (visible && !map.hasLayer(heat)) {
    fitHeatToZoom(layer);
    heat.addTo(map);
  }
  if (!visible && map.hasLayer(heat)) map.removeLayer(heat);
  if (visible) ensureLoaded(layer);
}

// Turning a layer on from the layers button loads it too.
map.on("overlayadd", (event) => {
  const layer = LAYERS.find((l) => heatLayers[l.key] === event.layer);
  if (layer) ensureLoaded(layer);
});

// ---------- Status panel ----------
function setStatus(layer, text) {
  document.querySelector(`#${layer.statusId} .value`).textContent = text;
}

function showMessage(text, isError) {
  const el = document.getElementById("message");
  el.textContent = text; // textContent, never innerHTML: messages can contain server text
  el.classList.toggle("error", Boolean(isError));
  el.hidden = false;
}

// ---------- Supabase ----------
function readConfig() {
  const config = window.RTB_CONFIG;
  if (window.RTB_CONFIG_MISSING || !config) {
    return { error: "frontend/config.js is missing.\nCopy config.example.js to config.js and " +
                    "add your Supabase URL and anon key." };
  }
  if (!config.supabaseUrl || !config.supabaseAnonKey ||
      config.supabaseUrl.includes("YOUR-PROJECT-REF") || config.supabaseAnonKey.includes("YOUR-ANON-KEY")) {
    return { error: "frontend/config.js still has the example values.\nAdd your Supabase URL and anon key." };
  }
  return { url: config.supabaseUrl.replace(/\/+$/, ""), key: config.supabaseAnonKey };
}

// A busy database can time out on one page ("canceling statement due to statement timeout",
// HTTP 500) or drop a connection. Try such a page again twice, a little later, before giving
// up on the layer. Errors like "permission denied" (4xx) are not retried: they won't change.
const RETRY_DELAYS_MS = [1000, 3000];

async function fetchWithRetry(url, options) {
  for (let attempt = 0; ; attempt++) {
    let response = null;
    try {
      response = await fetch(url, options);
    } catch (err) {
      if (attempt >= RETRY_DELAYS_MS.length) throw err; // network error, out of retries
    }
    const retryable = !response || response.status >= 500 || response.status === 408 ||
                      response.status === 429;
    if (!retryable || attempt >= RETRY_DELAYS_MS.length) return response;
    await new Promise((resolve) => setTimeout(resolve, RETRY_DELAYS_MS[attempt]));
  }
}

// New publishable keys (sb_publishable_...) go on the apikey header only: they are not
// JWTs, and Supabase rejects them as "Authorization: Bearer". The legacy anon key is a
// JWT (starts with "eyJ") and is sent on both, as Supabase expects for that key.
function apiHeaders(config) {
  const headers = { apikey: config.key };
  if (config.key.startsWith("eyJ")) headers.Authorization = `Bearer ${config.key}`;
  return headers;
}

// The whole layer in one request: the loaders store each layer as one list of [lat, lng]
// pairs in the map_points table (scripts/common.py, build_map_points), with the same rows
// and order as the pages below. Paging took ~160 requests per visit and kept Supabase's
// small database so busy that pages timed out. Returns null if the list isn't there (an
// older database) or anything is off, and the caller pages through the table as before.
async function fetchStoredPoints(config, layer) {
  const params = new URLSearchParams({ select: "point_count,points", layer: `eq.${layer.key}` });
  try {
    const response = await fetch(`${config.url}/rest/v1/map_points?${params}`,
                                 { headers: apiHeaders(config) });
    if (!response.ok) return null;
    const [row] = await response.json();
    if (!row || !Array.isArray(row.points) || row.points.length !== row.point_count) return null;
    // The same shape as the pages' rows, so nothing after this changes.
    return row.points.map(([latitude, longitude]) => ({ latitude, longitude }));
  } catch (err) {
    console.warn(`map_points ${layer.key}: ${err.message}; loading page by page`);
    return null;
  }
}

async function fetchPage(config, layer, offset, countRows) {
  const params = new URLSearchParams({
    select: "latitude,longitude",
    ...layer.filters, // PostgREST filters, e.g. or=(a.gt.0,b.gt.0)
    order: layer.orderBy,
    limit: String(PAGE_SIZE),
    offset: String(offset),
  });
  const headers = apiHeaders(config);
  if (countRows) headers.Prefer = "count=exact"; // ask for the total once, on the first page

  const response = await fetchWithRetry(`${config.url}/rest/v1/${layer.table}?${params}`, { headers });
  if (!response.ok) {
    // Supabase errors are JSON like {"code":"42501","message":"permission denied for table x",...}:
    // show just the message, so it fits in the legend.
    const body = await response.text();
    let detail = body.slice(0, 160);
    try { detail = JSON.parse(body).message || detail; } catch (_) { /* not JSON */ }
    throw new Error(`${layer.table}: HTTP ${response.status}, ${detail}`);
  }
  const rows = await response.json();
  // Content-Range looks like "0-999/81455": the number after the slash is the total.
  const total = countRows ? Number((response.headers.get("Content-Range") || "").split("/")[1]) : null;
  return { rows, total };
}

async function fetchAllPoints(config, layer, onProgress) {
  const stored = await fetchStoredPoints(config, layer);
  if (stored) {
    onProgress(stored.length, stored.length);
    return stored;
  }
  const first = await fetchPage(config, layer, 0, true);
  const points = first.rows;
  // Supabase may be set to send fewer rows than we asked for; use what it actually sent.
  const pageSize = first.rows.length;
  const total = Number.isFinite(first.total) ? first.total : null;
  onProgress(points.length, total);
  if (pageSize === 0 || total === null || points.length >= total) return points;

  const offsets = [];
  for (let offset = pageSize; offset < total; offset += pageSize) offsets.push(offset);

  // A few requests at a time: fast, without flooding the server.
  let next = 0;
  async function worker() {
    while (next < offsets.length) {
      const offset = offsets[next++];
      const page = await fetchPage(config, layer, offset, false);
      points.push(...page.rows);
      onProgress(points.length, total);
    }
  }
  await Promise.all(Array.from({ length: PARALLEL_REQUESTS }, worker));
  return points;
}

// ---------- Loading the points ----------
function toHeatPoints(rows) {
  const out = [];
  for (const { latitude, longitude } of rows) {
    if (Number.isFinite(latitude) && Number.isFinite(longitude)) out.push([latitude, longitude]);
  }
  return out;
}

async function loadLayer(config, layer) {
  setStatus(layer, "loading…");
  const rows = await fetchAllPoints(config, layer, (loaded, total) =>
    setStatus(layer, total ? `loading ${loaded.toLocaleString()} of ${total.toLocaleString()}…`
                           : `loading ${loaded.toLocaleString()}…`));
  setPoints(heatLayers[layer.key], toHeatPoints(rows));
  setStatus(layer, `${rows.length.toLocaleString()} points`);
}

const config = readConfig();
const loads = {}; // layer key -> its loading promise, so each layer loads once

function ensureLoaded(layer) {
  if (config.error) return Promise.resolve();
  if (!loads[layer.key]) {
    loads[layer.key] = loadLayer(config, layer).catch((err) => {
      console.error(err);
      setStatus(layer, "failed");
      showMessage(`Could not load: ${err.message}`, true);
      delete loads[layer.key]; // try again the next time it is shown
    });
  }
  return loads[layer.key];
}

function main() {
  if (config.error) {
    LAYERS.forEach((layer) => setStatus(layer, "not loaded"));
    showMessage(config.error, true);
    return;
  }
  for (const layer of LAYERS) {
    if (layer.visible) {
      heatLayers[layer.key].addTo(map);
      ensureLoaded(layer);
    } else {
      setStatus(layer, layer.hiddenStatus || "not shown");
    }
  }
}

// Shared with plan.js and ui.js.
window.RTB = { map, layersControl, setHeatVisible, readConfig, theme };

main();
