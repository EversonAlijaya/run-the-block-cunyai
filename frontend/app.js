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

// ---------- Map ----------
// Optional starting view from the URL, e.g. index.html?lat=40.718&lng=-74.012&z=15
const urlParams = new URLSearchParams(window.location.search);
const startLat = Number(urlParams.get("lat")), startLng = Number(urlParams.get("lng"));
const startZoom = Number(urlParams.get("z"));
// Optional layers to show at start, e.g. ?show=lights or ?show=crashes,lights. Without it,
// the mode buttons decide (ui.js): after dark also shows the streetlight layer.
const showFromUrl = urlParams.has("show") ? urlParams.get("show").split(",") : null;
if (showFromUrl) LAYERS.forEach((layer) => { layer.visible = showFromUrl.includes(layer.key); });

const map = L.map("map", { preferCanvas: true }).setView(
  urlParams.has("lat") && urlParams.has("lng") && Number.isFinite(startLat) && Number.isFinite(startLng)
    ? [startLat, startLng] : NYC_CENTER,
  Number.isFinite(startZoom) && startZoom >= 10 && startZoom <= 19 ? startZoom : 11);

// OpenStreetMap's own tiles: free for light use like this, no key needed.
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  className: "basemap", // shown in grayscale (style.css) so the heat colours stand out
  attribution:
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · ' +
    'Data: <a href="https://opendata.cityofnewyork.us/">NYC Open Data</a>',
}).addTo(map);

const layersControl = L.control.layers(null, null, { collapsed: true }).addTo(map);

// Heat layers by key, once loaded; ui.js switches them per mode through setHeatVisible.
const heatLayers = {};
function setHeatVisible(key, visible) {
  const layer = LAYERS.find((l) => l.key === key);
  if (!layer || showFromUrl) return; // a ?show= link wins over the mode buttons
  layer.visible = visible;
  const heat = heatLayers[key];
  if (heat && visible && !map.hasLayer(heat)) heat.addTo(map);
  if (heat && !visible && map.hasLayer(heat)) map.removeLayer(heat);
}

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

async function fetchPage(config, layer, offset, countRows) {
  const params = new URLSearchParams({
    select: "latitude,longitude",
    ...layer.filters, // PostgREST filters, e.g. or=(a.gt.0,b.gt.0)
    order: layer.orderBy,
    limit: String(PAGE_SIZE),
    offset: String(offset),
  });
  // New publishable keys (sb_publishable_...) go on the apikey header only: they are not
  // JWTs, and Supabase rejects them as "Authorization: Bearer". The legacy anon key is a
  // JWT (starts with "eyJ") and is sent on both, as Supabase expects for that key.
  const headers = { apikey: config.key };
  if (config.key.startsWith("eyJ")) headers.Authorization = `Bearer ${config.key}`;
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

// ---------- Heat layers ----------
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
  const heat = L.heatLayer(toHeatPoints(rows), {
    radius: 10,
    blur: 14,
    maxZoom: 16,
    max: heatMaxFor(map.getZoom(), layer.heatMaxAtCityZoom),
    minOpacity: HEAT_MIN_OPACITY,
    gradient: layer.gradient,
  });
  map.on("zoomend", () => heat.setOptions({ max: heatMaxFor(map.getZoom(), layer.heatMaxAtCityZoom) }));
  layersControl.addOverlay(heat, layer.label);
  heatLayers[layer.key] = heat;
  if (layer.visible) heat.addTo(map);
  setStatus(layer, `${rows.length.toLocaleString()} points`);
}

async function main() {
  const config = readConfig();
  if (config.error) {
    LAYERS.forEach((layer) => setStatus(layer, "not loaded"));
    showMessage(config.error, true);
    return;
  }
  const results = await Promise.allSettled(LAYERS.map((layer) => loadLayer(config, layer)));
  const failures = results
    .map((result, i) => [result, LAYERS[i]])
    .filter(([result]) => result.status === "rejected");
  for (const [result, layer] of failures) {
    setStatus(layer, "failed");
    console.error(result.reason);
  }
  if (failures.length) {
    showMessage("Could not load: " + failures.map(([r]) => r.reason.message).join("\n"), true);
  }
}

// Shared with plan.js and ui.js.
window.RTB = { map, layersControl, setHeatVisible, readConfig };

main();
