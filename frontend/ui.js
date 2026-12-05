// The app around the map: the request form on the left, the route and the time slider on the
// map, and the risk breakdown on the right. Routes come from Luigi's route API through planRoute()
// in plan.js (POST /plan, the format in frontend/README.md).

(() => { // own scope: share only through window.RTB / window.RTB_PLAN
  // Line colours for light and dark mode (the "Dark mode" button on the map, app.js).
  const COLORS = {
    light: { route: "#0B7A55", casing: "#ffffff", shortest: "#495057" },
    dark: { route: "#20C08A", casing: "#0b0f12", shortest: "#adb5bd" },
  };
  const theme = window.RTB.theme;
  const colors = () => COLORS[theme.isDark() ? "dark" : "light"];
  // The planner decides day or dark from the slider's hour and the real sunset (no buttons).
  const MODE_NAMES = { day: "daylight", night: "the dark" };
  // Which layers count in each mode (guide Step 16). Unused layers are greyed out.
  // The API also says which layers counted (route.risk.counted), e.g. crime when asked to avoid it.
  const MODE_LAYERS = { day: ["crash", "crime"], night: ["crash", "lighting", "crime"] };
  const MISSING = { crime: "No crime data for this area" };
  // How the weights are shown (route.risk.weights comes from the planner, rtb/risk.py).
  const WEIGHT_NAMES = { crash: "Crashes", lighting: "Dark streets", crime: "Reported crime",
                         park_bonus: "Car-free park paths" };
  const CRIME_NAMES = {
    "MURDER & NON-NEGL. MANSLAUGHTER": "Murder",
    "RAPE": "Rape",
    "SEX CRIMES": "Other sex crimes",
    "ROBBERY": "Robbery",
    "FELONY ASSAULT": "Felony assault",
    "ASSAULT 3 & RELATED OFFENSES": "Misdemeanor assault",
  };

  const { map, layersControl, setHeatVisible } = window.RTB;
  const { planRoute } = window.RTB_PLAN;

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const state = { mode: "day", km: 5, hasRoute: false, busy: false,
                  hour: 12, useHour: true, hourPending: false };

  // ---------- Route layers on the map ----------
  const shortestLine = L.polyline([], {
    color: colors().shortest, weight: 4, opacity: 0.8, dashArray: "8 8", interactive: false,
  });
  const routeCasing = L.polyline([], { color: colors().casing, weight: 9, opacity: 0.9, interactive: false });
  const routeLine = L.polyline([], { color: colors().route, weight: 5, opacity: 1, interactive: false });
  // Switch the line colours the moment the page switches between light and dark.
  theme.onChange(() => {
    shortestLine.setStyle({ color: colors().shortest });
    routeCasing.setStyle({ color: colors().casing });
    routeLine.setStyle({ color: colors().route });
    altGroup.eachLayer((l) => l.setStyle({ color: colors().route }));
  });
  const routeGroup = L.layerGroup([routeCasing, routeLine]);
  // Other routes on offer (the API's "alternatives"): thinner, faded lines in the route colour.
  // Tapping one, or its entry under "Routes to choose from", makes it the route on screen.
  const altGroup = L.layerGroup();
  const ALT_STYLE = { weight: 4, opacity: 0.5 };
  let basePlan = null; // the plan as the API sent it
  let options = [];    // [top pick, ...alternatives], numbered Route 1, 2, 3 in this order
  let chosen = 0;      // which option is the route on screen
  const startMarker = L.marker([0, 0], {
    // A pin with its tip on the spot, like the start of a route in a maps app.
    icon: L.divIcon({
      className: "",
      html: '<div class="start-pin"><span class="start-pin-head"></span><span class="start-pin-label">Start</span></div>',
      iconSize: [30, 40],
      iconAnchor: [15, 38],
    }),
    keyboard: false,
    zIndexOffset: 500,
    title: "Start",
  });
  // A to B only (an end address): a dark pin where the route ends.
  const endMarker = L.marker([0, 0], {
    icon: L.divIcon({
      className: "",
      html: '<div class="start-pin finish"><span class="start-pin-head"></span><span class="start-pin-label">Finish</span></div>',
      iconSize: [30, 40],
      iconAnchor: [15, 38],
    }),
    keyboard: false,
    zIndexOffset: 400,
    title: "Finish",
  });
  layersControl.addOverlay(routeGroup, "Your route");
  layersControl.addOverlay(shortestLine, "Shortest route");
  layersControl.addOverlay(altGroup, "Other routes");
  // For "Follow me" (follow.js): the route on screen as [lat, lng] pairs, empty before a route.
  window.RTB.routeCoordinates = () => routeLine.getLatLngs().map((p) => [p.lat, p.lng]);

  // Show the route as large as the map allows. On a phone that is the route alone, clear of
  // the banner at the top of the map and the buttons at the bottom; on a wide screen the
  // dashed shortest loop and the other routes on offer are kept in view too.
  // The map box may just have changed size (a sheet closed, a warning appeared, the phone's
  // keyboard went away), so Leaflet measures it again first. The jump is not animated: an
  // animated zoom that is interrupted leaves the map zoomed out, and Leaflet ignores a fit
  // asked for while another zoom is still running.
  const phoneLayout = window.matchMedia("(max-width: 960px)");
  function showRoute() {
    if (!routeLine.getLatLngs().length) return; // no route yet
    if (map._animatingZoom) { map.once("zoomend", showRoute); return; }
    const bounds = L.latLngBounds(routeLine.getLatLngs());
    if (!phoneLayout.matches) {
      if (shortestLine.getLatLngs().length) bounds.extend(shortestLine.getBounds()); // show both routes
      if (map.hasLayer(altGroup)) altGroup.eachLayer((l) => bounds.extend(l.getBounds())); // and the others
    }
    map.stop();
    map.invalidateSize({ animate: false });
    map.fitBounds(bounds, phoneLayout.matches
      // Room for the pins (40 px above their spot) under the time card and round buttons.
      ? { paddingTopLeft: [26, 112], paddingBottomRight: [26, 96], maxZoom: 17, animate: false }
      : { padding: [40, 40], maxZoom: 16, animate: false });
  }

  function drawPlan(plan, fit = true) {
    shortestLine.setLatLngs(plan.shortest ? plan.shortest.coordinates : []);
    routeCasing.setLatLngs(plan.route.coordinates);
    routeLine.setLatLngs(plan.route.coordinates);
    const start = plan.request.start;
    // The pin goes where the route itself begins (the street corner nearest the address).
    if (plan.route.coordinates.length) startMarker.setLatLng(plan.route.coordinates[0]);
    else if (Number.isFinite(start.lat) && Number.isFinite(start.lng)) startMarker.setLatLng([start.lat, start.lng]);
    // A to B: the finish pin where the route ends. A loop ends at its start: no second pin.
    const coords = plan.route.coordinates;
    if (plan.request.end && coords.length) endMarker.setLatLng(coords[coords.length - 1]).addTo(map);
    else endMarker.remove();
    altGroup.clearLayers();
    options.forEach((option, i) => {
      if (i === chosen) return;
      L.polyline(option.coordinates, { ...ALT_STYLE, color: colors().route })
        .bindTooltip(`Route ${i + 1}: ${km(option.length_m)}, risk ${option.risk.score}/100. Tap to use it.`,
                     { sticky: true })
        .on("click", () => chooseRoute(i))
        .addTo(altGroup);
    });
    for (const layer of [shortestLine, altGroup, routeGroup, startMarker]) {
      if (!map.hasLayer(layer)) layer.addTo(map);
    }
    routeGroup.eachLayer((l) => l.bringToFront());
    if (fit) showRoute();
  }

  // Fit now, and once more when the page has settled (the phone's sheet has finished sliding
  // away, a warning has appeared under the map).
  let fitAgain = null;
  function showRouteWhenSettled() {
    showRoute();
    clearTimeout(fitAgain);
    fitAgain = setTimeout(showRoute, 400);
  }
  // A finger or mouse on the map means the runner is looking around: leave the view alone.
  for (const type of ["pointerdown", "touchstart", "wheel"]) {
    map.getContainer().addEventListener(type, () => clearTimeout(fitAgain), { passive: true });
  }

  // ---------- Reading and setting the controls ----------
  function selectedKm() {
    if (state.km !== "other") return state.km;
    const n = Number($("#other-km").value);
    return Number.isFinite(n) ? Math.min(13, Math.max(1, n)) : 5;
  }

  function setMode(mode) {
    state.mode = mode;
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

  // The whole form is always sent. With text, what the text says wins and the form fills in
  // the rest (the API decides). Distance clicks and the slider re-plan without the text.
  function buildRequest(includeText) {
    const text = $("#ask").value.trim();
    const address = $("#start").value.trim();
    if (!address && !(includeText && text)) throw new Error("Type a start address, or ask in plain English.");
    const toEnd = !$("#end-section").hidden;
    const endAddress = $("#end").value.trim();
    if (toEnd && !endAddress) throw new Error("Type an end address, or press Loop.");
    return {
      text: includeText && text ? text : null,
      start: { address },
      end: toEnd ? { address: endAddress } : null, // null = a loop back to the start
      distance_km: selectedKm(),
      mode: state.mode,
      // The time slider's hour (null only for a ?mode= link: the planner picks the hour then).
      hour: state.useHour ? state.hour : null,
      preferences: readPreferences(),
    };
  }

  // The planner may change what was asked (it read the plain-English box), so the controls
  // show what it actually planned.
  function syncControls(request) {
    const mode = request.mode === "dark" ? "night" : request.mode;
    if (MODE_NAMES[mode] && mode !== state.mode) setMode(mode);
    // A to B: the route's length isn't a distance choice, so the buttons keep theirs.
    if (request.distance_km && !request.end) setDistance(Math.round(request.distance_km * 2) / 2);
    // Loop or A to B as planned (words asking for a loop close the end box). An older API
    // sends no "end" at all: leave the box as the runner left it.
    if ("end" in request) setEndPoint(Boolean(request.end), false);
    if (request.end && request.end.address) $("#end").value = request.end.address;
    for (const [name, on] of Object.entries(request.preferences || {})) {
      const box = $(`#planner input[name="${CSS.escape(name)}"]`);
      if (box) box.checked = Boolean(on);
    }
    if (request.start && request.start.address) $("#start").value = request.start.address;
    const hour = nycHour(request.time);
    if (hour !== null) setHour(hour);
  }

  // ---------- Time slider ----------
  // Plans are per hour. Dragging shows the hour; letting go re-plans for it, and the planner
  // decides day or dark by the real sunset. A plan read from the plain-English box ("tonight")
  // moves the slider to the hour it used.
  const hourLabel = (h) => `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`;
  // Two sliders show the same hour: the map's, and the plan form's (phones, where the form
  // covers the map's). The form's only picks the hour; "Find my route" plans it.
  function setHour(h) {
    state.hour = h;
    for (const id of ["hour", "form-hour"]) $(`#${id}`).value = String(h);
    for (const id of ["hour-value", "form-hour-value"]) $(`#${id}`).textContent = hourLabel(h);
  }
  // The hour a plan is for, in New York, rounded like the planner rounds (9:57 PM -> 10 PM).
  function nycHour(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    const [h, m] = d.toLocaleTimeString("en-US", { timeZone: "America/New_York", hourCycle: "h23",
                                                   hour: "2-digit", minute: "2-digit" }).split(":").map(Number);
    return (h + (m >= 30 ? 1 : 0)) % 24;
  }
  $("#hour").addEventListener("input", () => { $("#hour-value").textContent = hourLabel(Number($("#hour").value)); });
  $("#hour").addEventListener("change", () => {
    setHour(Number($("#hour").value));
    state.useHour = true;
    if (!state.hasRoute) return;
    if (state.busy) state.hourPending = true; // plan for the last hour once this one is back
    else findRoute(false);
  });
  $("#form-hour").addEventListener("input", () => {
    $("#form-hour-value").textContent = hourLabel(Number($("#form-hour").value));
  });
  $("#form-hour").addEventListener("change", () => {
    setHour(Number($("#form-hour").value));
    state.useHour = true;
  });

  // "40% fewer injury crashes and 25% fewer violent-crime reports than the shortest route."
  // (The hour is already in the card's "Run at 10 PM" line.)
  function renderHourInsight(plan) {
    const el = $("#hour-insight");
    const { route, shortest } = plan;
    const hour = nycHour(plan.request.time);
    if (!shortest || hour === null) { el.textContent = ""; return; }
    const change = (ours, theirs, what) => {
      if (!(theirs > 0)) return null; // no percentage of nothing
      const pct = Math.round(((theirs - ours) / theirs) * 100);
      if (pct === 0) return `as many ${what}`;
      return `${Math.abs(pct)}% ${pct > 0 ? "fewer" : "more"} ${what}`;
    };
    const ourCrime = route.risk.layers.crime;
    const theirCrime = shortest.risk.layers.crime;
    const parts = [
      change(route.crashes_passed, shortest.crashes_passed, "injury crashes"),
      ourCrime && theirCrime ? change(ourCrime.count, theirCrime.count, "violent-crime reports") : null,
    ].filter(Boolean);
    const sentence = parts.join(" and ");
    el.textContent = parts.length
      ? `${sentence.charAt(0).toUpperCase()}${sentence.slice(1)} than the shortest route.`
      : "The shortest route passes no reported crashes or crime either.";
  }

  // ---------- Right panel ----------
  const km = (m) => `${(m / 1000).toFixed(1)} km`;
  // OpenStreetMap joins a block's names with ";" ("Washington Square South; West 4th Street").
  const unique = (list) => [...new Set((list || []).flatMap((s) => String(s).split(/\s*[;/]\s*/))
    .filter((s) => s && s !== "path" && s !== "unnamed street"))];

  function runTime(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString("en-US", { timeZone: "America/New_York", weekday: "short",
                                       hour: "numeric", minute: "2-digit" });
  }

  // ---------- Choosing between routes ----------
  // The plan as it looks with option i as the route: the comparison with the shortest loop is
  // worked out again, and "Why this route" says how it differs from the top pick.
  function planFor(i) {
    const route = options[i];
    const top = options[0];
    const short = basePlan.shortest;
    if (i === 0) return basePlan;
    return {
      ...basePlan,
      route,
      comparison: short ? {
        crashes_avoided: Math.max(0, short.crashes_passed - route.crashes_passed),
        extra_m: route.length_m - short.length_m,
        score_difference: short.risk.score - route.risk.score,
      } : basePlan.comparison,
      explanation: `Route ${i + 1} runs mostly on different streets from Route 1, the planner's top ` +
        `pick (risk ${top.risk.score}/100). This one is ${km(route.length_m)} with a risk score of ` +
        `${route.risk.score}/100${route.risk.score > top.risk.score ? ", a little higher by the same measure" : ""}.`,
    };
  }

  function chooseRoute(i) {
    if (!basePlan || i === chosen || !options[i]) return;
    chosen = i;
    const shown = planFor(i);
    drawPlan(shown, false);
    renderResults(shown);
    document.dispatchEvent(new CustomEvent("rtb:route", { detail: shown }));
  }

  function renderOptions() {
    $("#route-options").hidden = options.length < 2;
    $("#route-option-list").replaceChildren(...options.map((option, i) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "route-option";
      button.setAttribute("aria-pressed", String(i === chosen));
      const title = document.createElement("strong");
      title.textContent = `Route ${i + 1}${i === 0 ? " · top pick" : ""}${i === chosen ? " · on the map" : ""}`;
      const facts = document.createElement("span"); // textContent: street names are server text
      // Name the streets only this route uses: every loop leaves from the same start.
      const elsewhere = new Set(options.filter((_, j) => j !== i).flatMap((o) => unique(o.main_streets)));
      const own = unique(option.main_streets).filter((s) => !elsewhere.has(s));
      const streets = (own.length ? own : unique(option.main_streets)).slice(0, 2).join(", ");
      facts.textContent = `${km(option.length_m)} · risk ${option.risk.score}/100` +
        (streets ? ` · via ${streets}` : "");
      button.append(title, facts);
      button.addEventListener("click", () => chooseRoute(i));
      return button;
    }));
  }

  function renderResults(plan) {
    const { route, shortest, comparison, request } = plan;
    const mode = request.mode === "dark" ? "night" : request.mode;
    $("#empty-state").hidden = true;
    $("#route-results").hidden = false;

    $("#score").textContent = String(route.risk.score);
    const streets = unique(route.main_streets).slice(0, 3).join(", ");
    const when = runTime(request.time);
    $("#route-facts").textContent = `${km(route.length_m)}` +
      (streets ? ` · mostly ${streets}` : "") + (when ? `. Planned for ${when}.` : "");

    const details = {
      crash: (l) => `${l.count} injury ${l.count === 1 ? "crash" : "crashes"} on these streets`,
      lighting: (l) => `${l.count} streetlight ${l.count === 1 ? "complaint" : "complaints"}`,
      crime: (l) => `${l.count} violent-crime ${l.count === 1 ? "report" : "reports"} · ` +
        `${perKm(l.count, route.length_m)} per km`,
    };
    const counted = route.risk.counted || MODE_LAYERS[mode] || [];
    for (const row of $$(".bar-row")) {
      const key = row.dataset.layer;
      const layer = route.risk.layers[key];
      const used = counted.includes(key);
      row.classList.toggle("unused", !used || !layer);
      row.querySelector(".fill").style.width = layer ? `${Math.round(layer.value * 100)}%` : "0";
      let detail = layer ? details[key](layer) : MISSING[key] || "No data";
      if (layer && !used) {
        detail += ` · not counted in ${MODE_NAMES[mode] || mode}`;
      }
      row.querySelector(".bar-detail").textContent = detail;
    }

    $("#why").textContent = plan.explanation || "";

    const cells = {
      length: [km(route.length_m), shortest && km(shortest.length_m)],
      minutes: [`${route.minutes} min`, shortest && `${shortest.minutes} min`],
      crashes: [String(route.crashes_passed), shortest && String(shortest.crashes_passed)],
      crime: [crimeCount(route), shortest && crimeCount(shortest)],
      "crime-rate": [crimeRate(route), shortest && crimeRate(shortest)],
      score: [String(route.risk.score), shortest && String(shortest.risk.score)],
    };
    const hasCrime = Boolean(route.risk.layers.crime);
    for (const [row, [ours, theirs]] of Object.entries(cells)) {
      const tr = $(`#comparison tr[data-row="${row}"]`);
      tr.hidden = row.startsWith("crime") && !hasCrime; // no crime data for this area
      const tds = tr.querySelectorAll("td");
      tds[0].textContent = ours;
      tds[1].textContent = theirs || "–";
    }
    renderWeighting(route.risk, mode);
    renderOptions();
    renderHourInsight(plan);
    $("#comparison-line").textContent = comparison ? comparisonSentence(comparison) : "";
  }

  // Reports per km of the loop, e.g. "2.4".
  function perKm(count, meters) {
    return meters > 0 ? (count / (meters / 1000)).toFixed(1) : "0";
  }
  const crimeCount = (r) => (r.risk.layers.crime ? String(r.risk.layers.crime.count) : "–");
  const crimeRate = (r) => (r.risk.layers.crime ? perKm(r.risk.layers.crime.count, r.length_m) : "–");

  // 1 -> "1.0", 0.5 -> "0.5", 0.25 -> "0.25" (one decimal unless a second one is needed).
  const num = (w) => { const n = Number(w); return Math.round(n * 100) % 10 ? n.toFixed(2) : n.toFixed(1); };
  const times = (w) => `×${num(w)}`;

  // "How this route is weighted": the weights the planner used for this route and mode.
  function renderWeighting(risk, mode) {
    const weights = risk.weights;
    $("#weighting").hidden = !weights;
    if (!weights) return; // an older planner that doesn't send weights
    const modeName = MODE_NAMES[mode] || mode;
    const items = [];
    for (const key of ["crash", "lighting", "crime"]) {
      const w = weights[key];
      const li = document.createElement("li");
      li.className = "weight-row";
      li.dataset.layer = key;
      const name = document.createElement("span");
      name.className = "weight-name";
      name.textContent = WEIGHT_NAMES[key];
      const value = document.createElement("span");
      value.className = "weight-value";
      const bar = document.createElement("span");
      bar.className = "weight-bar";
      const fill = document.createElement("span");
      fill.className = "fill";
      bar.append(fill);
      if (w === null || w === undefined) {
        value.textContent = "no data here";
        li.classList.add("unused");
      } else if (w === 0) {
        value.textContent = `not counted in ${modeName}`;
        li.classList.add("unused");
      } else {
        value.textContent = times(w);
        fill.style.width = `${Math.min(100, (w / 1.5) * 100)}%`;
      }
      li.append(name, value, bar);
      items.push(li);
    }
    const bonus = document.createElement("li");
    bonus.className = "weight-row bonus";
    const bonusName = document.createElement("span");
    bonusName.className = "weight-name";
    bonusName.textContent = WEIGHT_NAMES.park_bonus;
    const bonusValue = document.createElement("span");
    bonusValue.className = "weight-value";
    bonusValue.textContent = weights.park_bonus === 0
      ? "none after dark (paths empty out at night)"
      : `${num(weights.park_bonus).replace("-", "−")} (a bonus: no cars)`;
    bonus.append(bonusName, bonusValue);
    items.push(bonus);
    $("#weights").replaceChildren(...items);

    const parts = ["crash", "lighting", "crime"]
      .filter((k) => weights[k])
      .map((k) => `${num(weights[k])} × ${WEIGHT_NAMES[k].toLowerCase()}`);
    $("#weights-formula").textContent =
      `Each block's risk = ${parts.join(" + ")}, where 1.0 means an average nearby block at ` +
      "this hour. The route treats riskier blocks as longer, so it runs a little farther to " +
      "pass fewer reported problems.";

    // The crime severity table, only where crime data is loaded.
    const severity = risk.crime_severity;
    $("#crime-weights").hidden = !severity;
    if (severity) {
      const rows = Object.entries(severity)
        .sort((a, b) => b[1] - a[1])
        .map(([offense, w]) => {
          const tr = document.createElement("tr");
          const th = document.createElement("th");
          th.textContent = CRIME_NAMES[offense] || offense;
          const td = document.createElement("td");
          td.textContent = `${w} ${w === 1 ? "report" : "reports"}`;
          tr.append(th, td);
          return tr;
        });
      $("#crime-severity tbody").replaceChildren(...rows);
    }
  }

  function comparisonSentence({ crashes_avoided: avoided, extra_m: extra }) {
    const crashes = avoided > 0
      ? `Passes ${avoided} fewer reported injury ${avoided === 1 ? "crash" : "crashes"}`
      : "Passes about as many reported injury crashes";
    const length = Math.abs(extra) < 100 ? "at about the same length"
      : extra > 0 ? `for ${km(extra)} more running` : `and is ${km(-extra)} shorter`;
    return `${crashes} than the shortest route, ${length}.`;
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
    el.textContent = lines.join("\n"); // textContent: messages can contain server text
    el.classList.toggle("error", Boolean(isError));
    el.hidden = lines.length === 0;
  }

  // The planner (rtb/) answers some long loops with "That start point is more than 300 m
  // from any loaded street", though the start is fine: seen for 12 and 13 km from BMCC, where
  // 11 km from the same start works. Say what the runner can do about it instead.
  function explainPlanError(message, request) {
    if (!/300 m from any loaded street/.test(message)) return message;
    const asked = request && !request.text ? `a ${request.distance_km} km loop` : "a loop that long";
    return `The planner couldn't build ${asked} from this start. Try a shorter distance. ` +
           "If short loops fail too, the start is outside the streets we have loaded.";
  }

  // ---------- "Use my location" ----------
  // Fills the start box with the address nearest the runner. The planner takes a start as an
  // address, so the position is turned into one by NYC's own address service (GeoSearch, from
  // NYC Planning Labs), the same one the planner uses to find addresses.
  const REVERSE_URL = "https://geosearch.planninglabs.nyc/v2/reverse";
  const NYC_BOX = { south: 40.47, north: 40.93, west: -74.27, east: -73.68 };

  function showStartNote(text, isError) {
    const note = $("#start-note");
    note.textContent = text;
    note.classList.toggle("error", Boolean(isError));
    note.hidden = !text;
  }

  function whereAmI() {
    return new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject,
        { enableHighAccuracy: true, timeout: 15000, maximumAge: 30000 });
    });
  }

  async function useMyLocation() {
    const button = $("#use-location");
    if (!window.isSecureContext || !navigator.geolocation) {
      showStartNote("This browser can't share its location here. Type an address instead.", true);
      return;
    }
    button.disabled = true;
    button.textContent = "Locating…";
    showStartNote("Finding you… allow location if your browser asks.", false);
    try {
      const { latitude: lat, longitude: lng } = (await whereAmI()).coords;
      if (lat < NYC_BOX.south || lat > NYC_BOX.north || lng < NYC_BOX.west || lng > NYC_BOX.east) {
        throw new Error("You seem to be outside New York City. Run the Block plans routes in " +
                        "the five boroughs only: type an NYC address instead.");
      }
      const response = await fetch(`${REVERSE_URL}?point.lat=${lat.toFixed(5)}&point.lon=${lng.toFixed(5)}&size=1`);
      const found = response.ok ? await response.json() : null;
      const place = found && found.features && found.features[0] && found.features[0].properties;
      if (!place || !place.label) throw new Error("Couldn't find an address near you. Type one instead.");
      // Streets are loaded for Manhattan and Brooklyn so far (rtb/ai.py SUPPORTED_BOROUGHS).
      if (place.borough && !["Manhattan", "Brooklyn"].includes(place.borough)) {
        const where = place.borough === "Bronx" ? "the Bronx" : place.borough;
        throw new Error(`You're in ${where}, which is coming soon. ` +
                        "For now Run the Block plans routes in Manhattan and Brooklyn: type an address there.");
      }
      // "310 GREENWICH STREET, New York, NY, USA" -> "310 GREENWICH STREET, Manhattan"
      $("#start").value = place.name && place.borough ? `${place.name}, ${place.borough}` : place.label;
      showStartNote("Start set to the address nearest you.", false);
    } catch (err) {
      const reasons = {
        1: "Location is blocked for this site. Allow it in your browser's site settings, or type an address.",
        2: "Your location isn't available right now. Type an address instead.",
        3: "Finding your location took too long. Try again, or type an address.",
      };
      // A GeolocationPositionError has a code; anything else carries its own message.
      const blocked = typeof err.code === "number" && reasons[err.code];
      showStartNote(blocked || (err instanceof TypeError
        ? "Couldn't reach the address service. Type an address instead." : err.message), true);
    } finally {
      button.disabled = false;
      button.textContent = "Use my location";
    }
  }
  $("#use-location").addEventListener("click", useMyLocation);
  $("#start").addEventListener("input", () => showStartNote("", false));

  // ---------- Loop or A to B ----------
  // A loop by default. "Select an end point" shows an end box (its "Loop" button goes
  // back); with an end point the two places set the length, so the distance buttons hide.
  // moveFocus: false when a planned route switches it (syncControls), not the runner.
  function setEndPoint(on, moveFocus = true) {
    if ($("#end-section").hidden === !on) return; // already so
    $("#end-section").hidden = !on;
    $("#end-toggle").hidden = on;
    $("#distance-section").hidden = on;
    if (!on) $("#end").value = "";
    if (moveFocus) (on ? $("#end") : $("#end-toggle")).focus();
  }
  $("#end-toggle").addEventListener("click", () => setEndPoint(true));
  $("#loop-btn").addEventListener("click", () => setEndPoint(false));

  // ---------- Planning ----------
  async function findRoute(includeText) {
    if (state.busy) return;
    state.busy = true;
    const button = $("#find");
    button.disabled = true;
    button.textContent = "Finding your route…";
    $("#map-loading").hidden = false; // spinner over the map until the answer arrives
    document.dispatchEvent(new CustomEvent("rtb:planning"));
    showPlanMessage(["The first route in a new area takes a few seconds while its streets load."], false);
    let request = null;
    try {
      request = buildRequest(includeText);
      const plan = await planRoute(request);
      syncControls(plan.request);
      basePlan = plan;
      options = [plan.route, ...(plan.alternatives || [])]; // older APIs send no alternatives
      chosen = 0;
      drawPlan(plan);
      renderResults(plan);
      showWarnings(plan.warnings);
      showPlanMessage([], false);
      state.hasRoute = true;
      // The phone layout (mobile.js) puts the form away and shows the route in its bottom bar.
      document.dispatchEvent(new CustomEvent("rtb:route", { detail: plan }));
      showRouteWhenSettled(); // after the phone's sheet has been told to close
    } catch (err) {
      console.error(err);
      showPlanMessage([explainPlanError(err.message, request)], true);
      document.dispatchEvent(new CustomEvent("rtb:plan-failed"));
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = "Find my route";
      $("#map-loading").hidden = true;
      if (state.hourPending) { // the slider moved while planning
        state.hourPending = false;
        findRoute(false);
      }
    }
  }

  $("#planner").addEventListener("submit", (event) => {
    event.preventDefault();
    findRoute(true);
  });

  // Changing the distance re-plans the route on screen, from the buttons alone.
  $$("#distances button").forEach((button) => button.addEventListener("click", () => {
    const value = button.dataset.km;
    setDistance(value === "other" ? Number($("#other-km").value) || 8 : Number(value));
    if (value === "other") $("#other-km").focus();
    else if (state.hasRoute) findRoute(false);
  }));

  // ---------- Start ----------
  // Optional: ?km=10&go plans a route right away; ?ask=... fills the text box first. An old
  // ?mode=night link still works: the planner picks a dark hour and the slider follows.
  const params = new URLSearchParams(window.location.search);
  setMode(MODE_NAMES[params.get("mode")] ? params.get("mode") : "day");
  setHour(nycHour(new Date().toISOString()));
  state.useHour = !params.has("mode"); // a ?mode= link plans for that mode
  if (Number(params.get("km")) > 0) setDistance(Number(params.get("km")));
  if (params.has("ask")) $("#ask").value = params.get("ask");
  if (params.has("go")) findRoute(true);
})();
