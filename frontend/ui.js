// The app around the map: mode buttons, the request form on the left, the route on the map,
// and the risk breakdown on the right. Routes come from planRoute() in plan.js.

(() => { // own scope: share only through window.RTB / window.RTB_PLAN
  const COLORS = { route: "#0B7A55", shortest: "#343a40" };
  const MODE_NAMES = { day: "Daytime", night: "After dark", heat: "Heat advisory" };
  // Which layers count in each mode (guide Step 16). Unused layers are greyed out.
  const MODE_LAYERS = { day: ["crash"], night: ["crash", "lighting"], heat: ["crash", "heat"] };

  const { map, layersControl, setHeatVisible } = window.RTB;
  const { planRoute } = window.RTB_PLAN;

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const state = { mode: "day", km: 5, hasRoute: false, busy: false };

  // ---------- Route layers on the map ----------
  const shortestLine = L.polyline([], {
    color: COLORS.shortest, weight: 4, opacity: 0.85, dashArray: "8 8", interactive: false,
  });
  const routeCasing = L.polyline([], { color: "#ffffff", weight: 9, opacity: 0.9, interactive: false });
  const routeLine = L.polyline([], { color: COLORS.route, weight: 5, opacity: 1, interactive: false });
  const routeGroup = L.layerGroup([routeCasing, routeLine]);
  const startMarker = L.marker([0, 0], {
    icon: L.divIcon({ className: "", html: '<div class="start-marker"></div>', iconSize: [16, 16] }),
    keyboard: false,
    title: "Start and finish",
  });
  layersControl.addOverlay(routeGroup, "Your route");
  layersControl.addOverlay(shortestLine, "Shortest loop");

  function drawPlan(plan) {
    shortestLine.setLatLngs(plan.shortest ? plan.shortest.coordinates : []);
    routeCasing.setLatLngs(plan.route.coordinates);
    routeLine.setLatLngs(plan.route.coordinates);
    const start = plan.request.start;
    startMarker.setLatLng([start.lat, start.lng]);
    for (const layer of [shortestLine, routeGroup, startMarker]) {
      if (!map.hasLayer(layer)) layer.addTo(map);
    }
    routeGroup.eachLayer((l) => l.bringToFront());
    const bounds = routeLine.getBounds();
    if (plan.shortest) bounds.extend(shortestLine.getBounds()); // show both loops
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 16 });
  }

  // ---------- Reading and setting the controls ----------
  function selectedKm() {
    if (state.km !== "other") return state.km;
    const n = Number($("#other-km").value);
    return Number.isFinite(n) && n > 0 ? n : 5;
  }

  function setMode(mode) {
    state.mode = mode;
    $$(".mode").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
    setHeatVisible("crashes", true);
    setHeatVisible("lights", mode === "night");
  }

  function setDistance(km) {
    const preset = [3, 5, 10].includes(km) ? km : "other";
    state.km = preset;
    if (preset === "other") $("#other-km").value = km;
    $$("#distances button").forEach((b) =>
      b.setAttribute("aria-checked", String(b.dataset.km === String(preset))));
    $("#other-distance").hidden = preset !== "other";
  }

  function readPreferences() {
    const prefs = {};
    $$('#planner input[type="checkbox"]').forEach((box) => { prefs[box.name] = box.checked; });
    return prefs;
  }

  function buildRequest(includeText) {
    const text = $("#ask").value.trim();
    return {
      text: includeText && text ? text : null,
      start: { address: $("#start").value.trim() },
      distance_km: selectedKm(),
      mode: state.mode,
      preferences: readPreferences(),
    };
  }

  // The planner may change what was asked (it read the plain-English box), so the controls
  // show what it actually planned.
  function syncControls(request) {
    if (request.mode && request.mode !== state.mode) setMode(request.mode);
    if (request.distance_km) setDistance(request.distance_km);
    for (const [name, on] of Object.entries(request.preferences || {})) {
      const box = $(`#planner input[name="${CSS.escape(name)}"]`);
      if (box) box.checked = Boolean(on);
    }
  }

  // ---------- Right panel ----------
  const km = (m) => `${(m / 1000).toFixed(1)} km`;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  function renderResults(plan) {
    const { route, shortest, comparison } = plan;
    const mode = plan.request.mode;
    $("#empty-state").hidden = true;
    $("#route-results").hidden = false;

    $("#score").textContent = String(route.risk.score);
    const streets = (route.main_streets || []).slice(0, 2).join(", ");
    $("#route-facts").textContent =
      `${km(route.length_m)} · about ${route.minutes} min` + (streets ? ` · mostly ${streets}` : "");

    const details = {
      crash: (l) => `${l.count} injury ${l.count === 1 ? "crash" : "crashes"} nearby`,
      lighting: (l) => `${plural(l.count, "streetlight complaint")} nearby`,
      heat: () => "",
    };
    for (const row of $$(".bar-row")) {
      const key = row.dataset.layer;
      const layer = route.risk.layers[key];
      const used = MODE_LAYERS[mode].includes(key);
      row.classList.toggle("unused", !used || !layer);
      row.querySelector(".fill").style.width = layer ? `${Math.round(layer.value * 100)}%` : "0";
      let detail = layer ? details[key](layer) : "No heat data yet";
      if (layer && !used) detail += ` · not counted in ${MODE_NAMES[mode]}`;
      row.querySelector(".bar-detail").textContent = detail;
    }

    $("#why").textContent = plan.explanation || "";

    const cells = {
      length: [km(route.length_m), shortest && km(shortest.length_m)],
      minutes: [`${route.minutes} min`, shortest && `${shortest.minutes} min`],
      crashes: [String(route.crashes_passed), shortest && String(shortest.crashes_passed)],
      score: [String(route.risk.score), shortest && String(shortest.risk.score)],
    };
    for (const [row, [ours, theirs]] of Object.entries(cells)) {
      const tds = $(`#comparison tr[data-row="${row}"]`).querySelectorAll("td");
      tds[0].textContent = ours;
      tds[1].textContent = theirs || "–";
    }
    $("#comparison-line").textContent = comparison ? comparisonSentence(comparison) : "";
  }

  function comparisonSentence({ crashes_avoided: avoided, extra_m: extra }) {
    const crashes = avoided > 0
      ? `Passes ${avoided} fewer reported injury ${avoided === 1 ? "crash" : "crashes"}`
      : "Passes about as many reported injury crashes";
    const length = Math.abs(extra) < 100 ? "at about the same length"
      : extra > 0 ? `for ${km(extra)} more running` : `and is ${km(-extra)} shorter`;
    return `${crashes} than the shortest loop, ${length}.`;
  }

  function showPlanMessage(lines, isError) {
    const el = $("#plan-message");
    el.textContent = lines.join("\n"); // textContent: messages can contain server text
    el.classList.toggle("error", Boolean(isError));
    el.hidden = lines.length === 0;
  }

  // ---------- Planning ----------
  async function findRoute(includeText) {
    if (state.busy) return;
    state.busy = true;
    const button = $("#find");
    button.disabled = true;
    button.textContent = "Finding a route…";
    try {
      const plan = await planRoute(buildRequest(includeText));
      syncControls(plan.request);
      drawPlan(plan);
      renderResults(plan);
      showPlanMessage(plan.warnings || [], false);
      state.hasRoute = true;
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
    findRoute(true);
  });

  // Changing the mode or the distance re-plans the route on screen, from the buttons alone.
  $$(".mode").forEach((button) => button.addEventListener("click", () => {
    if (button.dataset.mode === state.mode) return;
    setMode(button.dataset.mode);
    if (state.hasRoute) findRoute(false);
  }));

  $$("#distances button").forEach((button) => button.addEventListener("click", () => {
    const value = button.dataset.km;
    setDistance(value === "other" ? Number($("#other-km").value) || 8 : Number(value));
    if (value === "other") $("#other-km").focus();
    else if (state.hasRoute) findRoute(false);
  }));

  // ---------- Start ----------
  // Optional: ?mode=night&km=10&go plans a route right away (handy for demos and testing).
  const params = new URLSearchParams(window.location.search);
  setMode(MODE_NAMES[params.get("mode")] ? params.get("mode") : "day");
  if (Number(params.get("km")) > 0) setDistance(Number(params.get("km")));
  if (params.has("go")) findRoute(false);
})();
