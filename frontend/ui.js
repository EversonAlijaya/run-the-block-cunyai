// The app around the map: mode buttons, the request form on the left, the route on the map,
// and the facts on the right. Routes come from Luigi's route API through planRoute() (plan.js).

(() => { // own scope: share only through window.RTB / window.RTB_PLAN
  const COLORS = { route: "#0B7A55", plain: "#495057", mid: "#F59F00", high: "#E8590C" };
  const MODE_NAMES = { day: "Daytime", dark: "After dark", heat: "Heat advisory" };
  const LAYERS_USED = {
    day: "Daytime counts reported crashes on each block, at this hour.",
    dark: "After dark counts reported crashes plus 311 streetlight complaints.",
    heat: "Heat advisory counts reported crashes; heat data isn't loaded yet.",
  };
  const PICKED = "the point you picked"; // the API's start_name for a lat/lon start

  const { map, layersControl, setHeatVisible } = window.RTB;
  const { planRoute } = window.RTB_PLAN;

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const state = {
    mode: "day",
    km: 5,
    busy: false,
    plan: null,        // the last answer
    start: null,       // [lat, lon] to send instead of the address, or null
    startFromMap: false, // true when `start` is a map click (not the last route's start)
    startLabel: null,  // what the address box showed when `start` was set
  };

  // ---------- Map layers ----------
  const plainLine = L.polyline([], {
    color: COLORS.plain, weight: 4, opacity: 0.8, dashArray: "8 8", interactive: false,
  });
  const routeCasing = L.polyline([], { color: "#ffffff", weight: 9, opacity: 0.9, interactive: false });
  const routeLine = L.polyline([], { color: COLORS.route, weight: 5, opacity: 1, interactive: false });
  const routeGreen = L.layerGroup([routeCasing, routeLine]);
  // The same route, one piece per block, coloured by the block's risk (1.0 = typical block).
  const routeByRisk = L.geoJSON(null, {
    style: (f) => ({ color: riskColor(f.properties.risk), weight: 6, opacity: 1 }),
    onEachFeature: (f, layer) =>
      layer.bindTooltip(`Block risk ${Number(f.properties.risk).toFixed(1)}× typical`, { sticky: true }),
  });
  const startMarker = L.marker([0, 0], {
    icon: L.divIcon({ className: "", html: '<div class="start-marker"></div>', iconSize: [16, 16] }),
    keyboard: false,
    title: "Start and finish",
  });
  layersControl.addOverlay(plainLine, "Shortest loop");

  function riskColor(risk) {
    if (risk >= 2) return COLORS.high;   // the API's "risky street": twice the typical block
    if (risk >= 1) return COLORS.mid;
    return COLORS.route;
  }

  function showRouteStyle() {
    const byRisk = $("#risk-colors").checked;
    $("#risk-key").hidden = !byRisk;
    if (!state.plan) return;
    const [show, hide] = byRisk ? [routeByRisk, routeGreen] : [routeGreen, routeByRisk];
    if (map.hasLayer(hide)) map.removeLayer(hide);
    if (!map.hasLayer(show)) show.addTo(map);
  }

  function drawPlan(plan) {
    plainLine.setLatLngs(plan.plain_route ? plan.plain_route.coords : []);
    routeCasing.setLatLngs(plan.route.coords);
    routeLine.setLatLngs(plan.route.coords);
    routeByRisk.clearLayers();
    if (plan.route.geojson) routeByRisk.addData(plan.route.geojson);
    startMarker.setLatLng(plan.request.start);
    if (plan.plain_route && !map.hasLayer(plainLine)) plainLine.addTo(map);
    if (!map.hasLayer(startMarker)) startMarker.addTo(map);
    showRouteStyle();
    const bounds = routeLine.getBounds();
    if (plan.plain_route) bounds.extend(plainLine.getBounds()); // show both loops
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 16 });
  }

  // Click the map to pick a start (sent as lat/lon).
  map.on("click", (event) => {
    const { lat, lng } = event.latlng;
    state.start = [Number(lat.toFixed(6)), Number(lng.toFixed(6))];
    state.startFromMap = true;
    state.startLabel = `Picked on the map (${lat.toFixed(4)}, ${lng.toFixed(4)})`;
    $("#start").value = state.startLabel;
    startMarker.setLatLng(event.latlng);
    if (!map.hasLayer(startMarker)) startMarker.addTo(map);
    showPlanMessage(["Start picked. Press Find my route."], false);
  });

  // ---------- Reading and setting the controls ----------
  function selectedKm() {
    if (state.km !== "other") return state.km;
    const n = Number($("#other-km").value);
    return Number.isFinite(n) ? Math.min(13, Math.max(1, n)) : 5;
  }

  function setMode(mode) {
    state.mode = mode;
    $$(".mode").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
    setHeatVisible("crashes", true);
    setHeatVisible("lights", mode === "dark");
  }

  function setDistance(km) {
    const preset = [3, 5, 10].includes(km) ? km : "other";
    state.km = preset;
    if (preset === "other") $("#other-km").value = km;
    $$("#distances button").forEach((b) =>
      b.setAttribute("aria-checked", String(b.dataset.km === String(preset))));
    $("#other-distance").hidden = preset !== "other";
  }

  const checkbox = (name) => $(`#planner input[name="${name}"]`);

  // The start: a lat/lon from a map click or from the last answer (when the address box hasn't
  // been changed since), otherwise the address, which the API looks up from the text.
  function startParams() {
    const address = $("#start").value.trim();
    if (state.start && address === state.startLabel) return { lat: state.start[0], lon: state.start[1] };
    return { address };
  }

  // "Find my route". With the plain-English box filled, the words decide the distance and time,
  // so only the text (plus the start and ticked preferences) is sent. Otherwise the form decides.
  function formParams() {
    const text = $("#ask").value.trim();
    const start = startParams();
    if (!text && !start.address && start.lat === undefined) {
      throw new Error("Type a start address, click the map, or ask in plain English.");
    }
    const namesPlace = /\b(from|starting at|start at|near)\b/i.test(text);
    if (text) {
      // lat/lon win over the text in the API, so a place named in the text ("from Prospect
      // Park") only beats the last route's start, never a start just clicked on the map.
      const useLatLon = start.lat !== undefined && (state.startFromMap || !namesPlace);
      return {
        text: start.address && !namesPlace ? `${text} from ${start.address}` : text,
        lat: useLatLon ? start.lat : undefined,
        lon: useLatLon ? start.lon : undefined,
        avoid_busy: checkbox("avoid_busy").checked || null,     // ticked = yes; unticked = let the text say
        prefer_parks: checkbox("prefer_parks").checked || null,
      };
    }
    return replanParams();
  }

  // The form alone (also used when the mode or distance changes on a route already shown).
  function replanParams() {
    const start = startParams();
    return {
      text: start.address ? `loop from ${start.address}` : null,
      lat: start.lat, lon: start.lon,
      km: selectedKm(),
      mode: state.mode,
      avoid_busy: checkbox("avoid_busy").checked,
      prefer_parks: checkbox("prefer_parks").checked,
    };
  }

  // Show what the planner actually understood.
  function syncControls(request) {
    if (MODE_NAMES[request.mode] && request.mode !== state.mode) setMode(request.mode);
    if (request.km) setDistance(Math.round(request.km * 2) / 2);
    checkbox("avoid_busy").checked = Boolean(request.avoid_busy);
    checkbox("prefer_parks").checked = Boolean(request.prefer_parks);
    state.start = request.start;
    state.startFromMap = false;
    if (request.start_name && request.start_name !== PICKED) $("#start").value = request.start_name;
    state.startLabel = $("#start").value.trim();
  }

  // ---------- Right panel ----------
  const kmText = (km) => `${Number(km).toFixed(1)} km`;
  // OpenStreetMap joins a block's names with ";" ("Washington Square South; West 4th Street").
  const unique = (list) => [...new Set((list || []).flatMap((s) => String(s).split(/\s*[;/]\s*/))
    .filter((s) => s && s !== "path" && s !== "unnamed street"))];
  const one = (n) => (Math.round(n * 10) / 10).toString();

  function setPair(measure, ours, theirs, format) {
    const row = $(`.pair-row[data-measure="${measure}"]`);
    const top = Math.max(ours, theirs, measure === "risk" ? 2 : 1);
    row.querySelector(".fill.ours").style.width = `${Math.round((ours / top) * 100)}%`;
    row.querySelector(".fill.theirs").style.width = `${Math.round((theirs / top) * 100)}%`;
    row.querySelector(".ours-num").textContent = format(ours);
    row.querySelector(".theirs-num").textContent = format(theirs);
  }

  function renderResults(plan) {
    const { route, plain_route: plain, facts, request } = plan;
    $("#empty-state").hidden = true;
    $("#route-results").hidden = false;

    $("#score").textContent = `${facts.risk_reduction_pct}%`;
    const streets = unique(facts.main_streets).slice(0, 3).join(", ");
    const bits = [`${kmText(facts.route_km)} · about ${facts.minutes_at_6_min_per_km} min.`];
    if (streets) bits.push(`Mostly ${streets}.`);
    if (facts.park_and_greenway_km > 0) bits.push(`${kmText(facts.park_and_greenway_km)} on park paths and greenways.`);
    if ((facts.running_tracks_passed || []).length) bits.push(`Passes ${facts.running_tracks_passed.join(", ")}.`);
    $("#route-facts").textContent = bits.join(" ");

    setPair("risk", route.mean_risk, plain ? plain.mean_risk : 0, (n) => n.toFixed(2));
    setPair("hotspots", facts.crash_hotspots_passed, facts.plain_route_crash_hotspots_passed, String);
    setPair("hurt", facts.route_people_hurt_near_this_hour, facts.plain_route_people_hurt_near_this_hour, one);
    $("#hurt-period").textContent = facts.history_period || "";
    $("#layers-used").textContent = `${LAYERS_USED[request.mode] || ""} Run time: ${facts.time}.`;

    $("#why").textContent = plan.explanation || "";
    $("#why-by").textContent = plan.explained_by && plan.explained_by !== "rules"
      ? `Written by ${plan.explained_by} from the facts above.` : "Written from the facts above.";

    const cells = {
      length: [kmText(route.km), plain && kmText(plain.km)],
      minutes: [`${Math.round(route.km * 6)} min`, plain && `${Math.round(plain.km * 6)} min`],
      hotspots: [String(facts.crash_hotspots_passed), String(facts.plain_route_crash_hotspots_passed)],
      risk: [route.mean_risk.toFixed(2), plain && plain.mean_risk.toFixed(2)],
    };
    for (const [row, [ours, theirs]] of Object.entries(cells)) {
      const tds = $(`#comparison tr[data-row="${row}"]`).querySelectorAll("td");
      tds[0].textContent = ours;
      tds[1].textContent = theirs || "–";
    }
    const lines = [];
    if (facts.crash_hotspots_avoided > 0) {
      lines.push(`Avoids ${facts.crash_hotspots_avoided} crash ${facts.crash_hotspots_avoided === 1 ? "hotspot" : "hotspots"} the shortest loop passes.`);
    }
    if ((facts.avoided_streets || []).length) lines.push(`Skips ${facts.avoided_streets.join(", ")}.`);
    $("#comparison-line").textContent = lines.join(" ");

    $("#data-note").textContent = facts.data_note || "";
    $("#data-note").hidden = !facts.data_note;
  }

  function showWarnings(warnings) {
    const list = $("#map-warnings");
    list.replaceChildren(...(warnings || []).map((w) => {
      const li = document.createElement("li");
      li.textContent = w; // textContent: warnings are server text
      return li;
    }));
    list.hidden = list.children.length === 0;
  }

  function showPlanMessage(lines, isError) {
    const el = $("#plan-message");
    el.textContent = lines.join("\n");
    el.classList.toggle("error", Boolean(isError));
    el.hidden = lines.length === 0;
  }

  // ---------- Planning ----------
  async function findRoute(makeParams) {
    if (state.busy) return;
    state.busy = true;
    const button = $("#find");
    button.disabled = true;
    button.textContent = "Finding a route…";
    showPlanMessage(["The first route in a new area takes a few seconds while its streets load."], false);
    try {
      const plan = await planRoute(makeParams());
      state.plan = plan;
      syncControls(plan.request);
      drawPlan(plan);
      renderResults(plan);
      showWarnings(plan.warnings);
      showPlanMessage([], false);
    } catch (err) {
      console.error(err);
      showPlanMessage([err.message], true);
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = "Find my route";
    }
  }

  $("#planner").addEventListener("submit", (event) => {
    event.preventDefault();
    findRoute(formParams);
  });

  $("#risk-colors").addEventListener("change", showRouteStyle);

  // Changing the mode or the distance re-plans the route on screen.
  $$(".mode").forEach((button) => button.addEventListener("click", () => {
    if (button.dataset.mode === state.mode) return;
    setMode(button.dataset.mode);
    if (state.plan) findRoute(replanParams);
  }));

  $$("#distances button").forEach((button) => button.addEventListener("click", () => {
    const value = button.dataset.km;
    setDistance(value === "other" ? Number($("#other-km").value) || 8 : Number(value));
    if (value === "other") $("#other-km").focus();
    else if (state.plan) findRoute(replanParams);
  }));

  // ---------- Start ----------
  // Optional: ?mode=dark&km=10&go plans a route from the address box right away;
  // ?ask=... fills the plain-English box first.
  const params = new URLSearchParams(window.location.search);
  setMode(MODE_NAMES[params.get("mode")] ? params.get("mode") : "day");
  if (Number(params.get("km")) > 0) setDistance(Number(params.get("km")));
  if (params.has("ask")) $("#ask").value = params.get("ask");
  if (params.has("go")) findRoute(formParams);
})();
