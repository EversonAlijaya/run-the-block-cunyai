// SOS: a small red button, always in view (also during Follow me, and in the phone's top bar
// so no sheet covers it). Tapping it opens
// a sheet that asks "Call 911?", with a big "Call 911" link and "Cancel", so nobody dials by
// accident. The page never dials by itself: the call only starts when the runner taps the
// link, and the phone then asks once more.
//
// Under the buttons the sheet shows where the runner is (coordinates and the nearest
// address), to read out to the dispatcher. That appears only when location is already
// allowed for this site, or after the runner taps "Show my location": opening the sheet
// never makes the browser ask for anything.
//
// Everything here is self-contained: this file adds its own button and sheet to the page
// (styles in style.css, "SOS"), so index.html only needs the script tag.

(() => { // own scope
  const mapWrap = document.getElementById("map-wrap");
  if (!mapWrap) return;

  // NYC's own address service (GeoSearch, by NYC Planning Labs): the one "Use my location" uses.
  const REVERSE_URL = "https://geosearch.planninglabs.nyc/v2/reverse";
  const WATCH_OPTIONS = { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 };
  const ASK_AGAIN_M = 30; // look the address up again after moving this far

  // ---------- The button and the sheet ----------
  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs || {})) node.setAttribute(name, value);
    if (text) node.textContent = text;
    return node;
  }

  const button = el("button", {
    type: "button", id: "sos", class: "map-btn", "aria-haspopup": "dialog",
    "aria-label": "SOS: emergency help", title: "Emergency: call 911",
  }, "SOS");
  mapWrap.append(button);

  const overlay = el("div", { id: "sos-overlay", hidden: "" });
  const sheet = el("div", {
    id: "sos-sheet", role: "alertdialog", "aria-modal": "true",
    "aria-labelledby": "sos-title", "aria-describedby": "sos-hint",
  });
  const title = el("h2", { id: "sos-title" }, "Call 911?");
  const hint = el("p", { id: "sos-hint" }, "For an emergency. Your phone will ask before it dials.");
  const call = el("a", { id: "sos-call", href: "tel:911" }, "Call 911");
  const cancel = el("button", { type: "button", id: "sos-cancel" }, "Cancel");

  const where = el("div", { id: "sos-where" });
  const whereTitle = el("p", { class: "sos-label" }, "Your location, to read to the dispatcher");
  const coords = el("p", { id: "sos-coords" });
  const street = el("p", { id: "sos-street" });
  const note = el("p", { id: "sos-note", role: "status" });
  const locate = el("button", { type: "button", id: "sos-locate", hidden: "" }, "Show my location");
  where.append(whereTitle, coords, street, note, locate);

  sheet.append(title, hint, call, cancel, where);
  overlay.append(sheet);
  document.body.append(overlay);

  // ---------- Where the runner is ----------
  let watchId = null;
  let askedAt = null;   // [lat, lng] the address was last looked up for
  let lookup = null;    // the address request in flight

  function metersBetween(a, b) {
    const dLat = (b[0] - a[0]) * 111320;
    const dLng = (b[1] - a[1]) * 111320 * Math.cos((a[0] * Math.PI) / 180);
    return Math.hypot(dLat, dLng);
  }

  // "40.71800° N, 74.01190° W": five decimals is about one meter.
  function coordText(lat, lng) {
    return `${Math.abs(lat).toFixed(5)}° ${lat >= 0 ? "N" : "S"}, ` +
           `${Math.abs(lng).toFixed(5)}° ${lng >= 0 ? "E" : "W"}`;
  }

  async function findStreet(lat, lng) {
    if (lookup) lookup.abort();
    lookup = new AbortController();
    askedAt = [lat, lng];
    try {
      const response = await fetch(
        `${REVERSE_URL}?point.lat=${lat.toFixed(5)}&point.lon=${lng.toFixed(5)}&size=1`,
        { signal: lookup.signal });
      const found = response.ok ? await response.json() : null;
      const place = found && found.features && found.features[0] && found.features[0].properties;
      if (!place || !(place.name || place.label)) { street.textContent = ""; return; }
      const name = place.name && place.borough ? `${place.name}, ${place.borough}` : place.label;
      street.textContent = `Nearest address: ${name}`; // textContent: the name comes from outside
    } catch (err) {
      if (err.name !== "AbortError") street.textContent = ""; // offline: the coordinates still show
    }
  }

  function onPosition(position) {
    const { latitude: lat, longitude: lng, accuracy } = position.coords;
    coords.textContent = coordText(lat, lng);
    note.textContent = Number.isFinite(accuracy) ? `Accurate to about ${Math.round(accuracy)} m.` : "";
    locate.hidden = true;
    if (!askedAt || metersBetween(askedAt, [lat, lng]) > ASK_AGAIN_M) findStreet(lat, lng);
  }

  function onError(error) {
    if (coords.textContent) return; // a later hiccup: keep the last position on screen
    const reasons = {
      1: "Location is off for this site. Tell the dispatcher the nearest street corner you can see.",
      2: "Your location isn't available right now. Tell the dispatcher the nearest street corner you can see.",
      3: "Still looking for your location…",
    };
    note.textContent = reasons[error.code] || "Couldn't get your location.";
    if (error.code === 1) stopWatching();
  }

  function startWatching() {
    if (watchId !== null) return;
    locate.hidden = true;
    if (!coords.textContent) note.textContent = "Finding you…";
    watchId = navigator.geolocation.watchPosition(onPosition, onError, WATCH_OPTIONS);
  }

  function stopWatching() {
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = null;
    if (lookup) lookup.abort();
  }

  // Is location already allowed here? "granted", "denied", or "ask" (unknown counts as ask).
  async function locationState() {
    const follow = document.getElementById("follow");
    if (follow && follow.dataset.state && follow.dataset.state !== "off") return "granted"; // Follow me is running
    try {
      const status = await navigator.permissions.query({ name: "geolocation" });
      return status.state === "granted" || status.state === "denied" ? status.state : "ask";
    } catch (_) { return "ask"; } // older browsers can't say
  }

  async function showWhere() {
    coords.textContent = "";
    street.textContent = "";
    note.textContent = "";
    locate.hidden = true;
    askedAt = null;
    if (!window.isSecureContext || !navigator.geolocation) {
      note.textContent = "This browser can't share its location here. Tell the dispatcher the nearest street corner you can see.";
      return;
    }
    const state = await locationState();
    if (overlay.hidden) return; // closed while asking
    if (state === "granted") startWatching();
    else if (state === "denied") onError({ code: 1 });
    else locate.hidden = false; // the browser will ask only if the runner taps this
  }
  locate.addEventListener("click", startWatching);

  // ---------- Opening and closing ----------
  let openedBy = null;

  function open() {
    if (!overlay.hidden) return;
    openedBy = document.activeElement;
    overlay.hidden = false;
    button.setAttribute("aria-expanded", "true");
    cancel.focus(); // not "Call 911": a stray Enter must not start a call
    showWhere();
  }

  function close() {
    if (overlay.hidden) return;
    overlay.hidden = true;
    button.setAttribute("aria-expanded", "false");
    stopWatching();
    if (openedBy && openedBy.focus) openedBy.focus();
  }

  button.addEventListener("click", open);
  cancel.addEventListener("click", close);
  overlay.addEventListener("click", (event) => { if (event.target === overlay) close(); });
  document.addEventListener("keydown", (event) => {
    if (overlay.hidden) return;
    if (event.key === "Escape") { event.stopPropagation(); close(); return; }
    if (event.key !== "Tab") return;
    // Keep Tab inside the sheet while it is open.
    const stops = [call, cancel, locate].filter((node) => !node.hidden);
    const first = stops[0], last = stops[stops.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }, true);

  window.RTB = window.RTB || {};
  window.RTB.sos = { open, close, coordText }; // for tests
})();
