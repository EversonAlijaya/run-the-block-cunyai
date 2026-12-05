// The phone layout (style.css, "Phones"): the map fills the screen, and the request form and
// the route details are sheets that slide up from the bottom. A bar along the bottom shows the
// route in one line and opens either sheet. On a wide screen none of this is active: the three
// columns stay as they are.
//
// ui.js tells this file what the planner is doing through three events on document:
//   rtb:planning     a route was asked for
//   rtb:route        a route arrived (event.detail is the plan)
//   rtb:plan-failed  the planner answered with an error (shown in the form)

(() => { // own scope: share only through window.RTB
  const { map, layersControl } = window.RTB;
  const phone = window.matchMedia("(max-width: 960px)");
  const body = document.body;
  const planner = document.getElementById("planner");
  const results = document.getElementById("results");
  const summary = document.getElementById("bar-summary");
  const planButton = document.getElementById("bar-plan");
  const detailsButton = document.getElementById("bar-details");
  const legend = document.getElementById("map-legend");
  const legendToggle = document.getElementById("legend-toggle");

  const NO_ROUTE = "Pick a start and a distance.";
  let routeLine = ""; // the route on screen in one line, "" before the first route

  // ---------- Sheets ----------
  // name: "plan" (the form), "route" (the details) or "closed" (just the map).
  function setSheet(name) {
    body.dataset.sheet = name;
    // A sheet that is off screen must not take keyboard focus or be read by a screen reader.
    planner.inert = phone.matches && name !== "plan";
    results.inert = phone.matches && name !== "route";
  }

  function showBar() {
    summary.textContent = routeLine || NO_ROUTE;
    planButton.textContent = routeLine ? "Edit" : "Plan a route";
    planButton.classList.toggle("primary", !routeLine);
    detailsButton.hidden = !routeLine;
  }

  planButton.addEventListener("click", () => setSheet("plan"));
  detailsButton.addEventListener("click", () => setSheet("route"));
  document.querySelectorAll("[data-sheet-close]").forEach((button) =>
    button.addEventListener("click", () => setSheet("closed")));
  // Tapping the map, pressing Escape, or starting "Follow me" puts the sheet away.
  map.on("click", () => { if (phone.matches) setSheet("closed"); });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && phone.matches) setSheet("closed");
  });
  document.getElementById("follow").addEventListener("click", () => {
    if (phone.matches) setSheet("closed");
  });

  // ---------- What the planner is doing ----------
  document.addEventListener("rtb:planning", () => {
    summary.textContent = "Finding a safer route…";
    if (phone.matches) setSheet("closed"); // show the map, and the spinner on it, right away
  });

  document.addEventListener("rtb:route", (event) => {
    const { route } = event.detail;
    routeLine = `${(route.length_m / 1000).toFixed(1)} km · ${route.minutes} min · risk ${route.risk.score}/100`;
    showBar();
    if (phone.matches) setSheet("closed"); // show the route on the whole map
  });

  document.addEventListener("rtb:plan-failed", () => {
    showBar();
    if (phone.matches) setSheet("plan"); // the error is shown in the form
  });

  // ---------- Legend ----------
  // On a phone the legend would cover the route, so it starts as a small button.
  function setLegend(open) {
    legend.classList.toggle("collapsed", !open);
    legendToggle.setAttribute("aria-expanded", String(open));
    legendToggle.textContent = open ? "Hide legend" : "Legend";
  }
  legendToggle.addEventListener("click", () => setLegend(legend.classList.contains("collapsed")));

  // ---------- The layers menu ----------
  // Open, it would sit under the Follow me readout and the Dark mode button (same corner).
  // While it is open those two step aside (style.css, "layers-open").
  const layersBox = layersControl.getContainer();
  new MutationObserver(() => {
    body.classList.toggle("layers-open", layersBox.classList.contains("leaflet-control-layers-expanded"));
  }).observe(layersBox, { attributes: true, attributeFilter: ["class"] });

  // ---------- Keep the page itself still ----------
  // The page is one fixed screen: only the map and the sheets move. iPhones can still slide
  // or zoom the page itself (a pinch on a bar, the keyboard opening on a text box), which
  // leaves the map shifted sideways with a strip of background showing. Put it back.
  function typing() {
    const el = document.activeElement;
    return Boolean(el && /^(INPUT|TEXTAREA)$/.test(el.tagName));
  }
  function pinPage() {
    if (!phone.matches) return;
    // While a text box is in use the phone may need the page moved up to show it: only undo
    // sideways movement then.
    const keepY = typing();
    if (window.scrollX || (!keepY && window.scrollY)) window.scrollTo(0, keepY ? window.scrollY : 0);
    for (const el of [document.documentElement, body, document.getElementById("layout")]) {
      if (el.scrollLeft) el.scrollLeft = 0;
      if (!keepY && el.scrollTop) el.scrollTop = 0;
    }
  }
  window.addEventListener("scroll", pinPage, { passive: true });
  document.addEventListener("focusout", () => setTimeout(pinPage, 100)); // keyboard closing
  if (window.visualViewport) window.visualViewport.addEventListener("resize", pinPage);
  // Safari only: a pinch that starts off the map would zoom the whole page.
  document.addEventListener("gesturestart", (event) => { if (phone.matches) event.preventDefault(); });

  // ---------- Start, and when the screen changes size (a phone turned sideways) ----------
  phone.addEventListener("change", () => setSheet(body.dataset.sheet || "plan"));
  setLegend(false);
  showBar();
  setSheet("plan");
})();
