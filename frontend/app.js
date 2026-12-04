// NYC heatmap of crashes and 311 streetlight complaints, read straight from Supabase.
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
    label: "Crashes that hurt a pedestrian or cyclist",
    statusId: "status-crashes",
    visible: true,
    heatMaxAtCityZoom: 4, // see "Heat colouring" below
    // From faint yellow to deep red as crashes pile up.
    gradient: { 0.2: "#ffffb2", 0.4: "#fecc5c", 0.6: "#fd8d3c", 0.8: "#f03b20", 1.0: "#d7191c" },
  },
  {
    key: "lights",
    table: "streetlight_complaints", // loaded by scripts/load_streetlights.py (all of NYC, 2 years)
    orderBy: "unique_key",
    filters: {},
    label: "Streetlight complaints",
    statusId: "status-lights",
    visible: false,
    heatMaxAtCityZoom: 8, // ~2.7x as many points as the crash layer, so a higher scale
    // From pale green to deep blue.
    gradient: { 0.2: "#ffffcc", 0.4: "#a1dab4", 0.6: "#41b6c4", 0.8: "#2c7fb8", 1.0: "#253494" },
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
// Optional layers to show at start, e.g. ?show=lights or ?show=crashes,lights
if (urlParams.has("show")) {
  const show = urlParams.get("show").split(",");
  LAYERS.forEach((layer) => { layer.visible = show.includes(layer.key); });
}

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

const layersControl = L.control.layers(null, null, { collapsed: false }).addTo(map);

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

  const response = await fetch(`${config.url}/rest/v1/${layer.table}?${params}`, { headers });
  if (!response.ok) {
    const body = await response.text();
    throw new Error(`${layer.table}: HTTP ${response.status} ${body.slice(0, 200)}`);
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

main();
