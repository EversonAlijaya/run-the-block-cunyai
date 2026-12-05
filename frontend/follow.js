// "Follow me": shows the runner's live position on the map and keeps the map centred on it.
//
// Uses the browser's own location (navigator.geolocation.watchPosition), which only works on
// a secure page: https:// or localhost. The position stays in the browser; nothing is sent
// anywhere. With a route on screen it also says how far along the route the runner is.
//
// Like a maps app, the dot has a see-through cone showing which way the phone faces. That
// comes from the phone's compass (DeviceOrientationEvent): "webkitCompassHeading" on iPhone,
// which first needs the runner's OK (asked when Follow me is tapped), and
// "deviceorientationabsolute" on Android. Without a compass, the direction of travel from GPS
// is used while the runner is moving.
//
// The button has three states:
//   off        nothing is tracked
//   following  the dot moves and the map stays centred on it
//   paused     the runner dragged the map: the dot still moves, the map stays put ("Re-center")

(() => { // own scope: share only through window.RTB
  const { map } = window.RTB;
  const button = document.getElementById("follow");
  const statusEl = document.getElementById("follow-status");

  const FOLLOW_ZOOM = 17;      // close enough to read street names while running
  const ON_ROUTE_M = 35;       // phone GPS is often 10–30 m off between tall buildings
  const WATCH_OPTIONS = { enableHighAccuracy: true, maximumAge: 2000, timeout: 20000 };

  let state = "off";
  let watchId = null;
  let wakeLock = null;
  let lastAlong = 0;           // meters along the route at the last position
  let lastPosition = null;

  const dot = L.marker([0, 0], {
    icon: L.divIcon({
      className: "",
      html: '<div class="me"><div class="me-cone" hidden></div><div class="me-dot"></div></div>',
      iconSize: [18, 18],
    }),
    keyboard: false, interactive: false, zIndexOffset: 1000, title: "You are here",
  });
  const accuracyRing = L.circle([0, 0], {
    radius: 0, color: "#1a73e8", weight: 1, opacity: 0.5, fillOpacity: 0.12, interactive: false,
  });

  // ---------- Where on the route is this position? ----------
  // Works in flat meters around the position, which is exact enough across a few km.
  // Returns { offM: meters from the route, alongM: meters run so far, totalM } or null.
  function routeProgress(lat, lng, route, previousAlongM) {
    if (!route || route.length < 2) return null;
    const mPerLat = 110540, mPerLng = 111320 * Math.cos(lat * Math.PI / 180);
    const pts = route.map(([la, ln]) => [(ln - lng) * mPerLng, (la - lat) * mPerLat]);
    const candidates = [];
    let total = 0;
    for (let i = 0; i < pts.length - 1; i++) {
      const [ax, ay] = pts[i], [bx, by] = pts[i + 1];
      const dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy);
      // t: how far along this block the closest point is (0 = its start, 1 = its end).
      const t = len === 0 ? 0 : Math.max(0, Math.min(1, -(ax * dx + ay * dy) / (len * len)));
      candidates.push({ offM: Math.hypot(ax + t * dx, ay + t * dy), alongM: total + t * len });
      total += len;
    }
    // A loop passes the same place more than once (start and finish at least). Among the
    // blocks about as close as the closest, take the first one at or just ahead of where the
    // runner was: runners move forward. If there is none, take the one nearest to that point.
    const nearest = Math.min(...candidates.map((c) => c.offM));
    const close = candidates.filter((c) => c.offM <= nearest + 25);
    const ahead = close.filter((c) => c.alongM >= previousAlongM - 15);
    const best = ahead.length
      ? ahead.reduce((a, b) => (a.alongM <= b.alongM ? a : b))
      : close.reduce((a, b) => (Math.abs(a.alongM - previousAlongM) <= Math.abs(b.alongM - previousAlongM) ? a : b));
    return { offM: nearest, alongM: best.alongM, totalM: total };
  }

  const km = (m) => `${(m / 1000).toFixed(1)} km`;
  const meters = (m) => (m < 1000 ? `${Math.round(m / 10) * 10} m` : km(m));

  function showStatus(text, isError) {
    statusEl.textContent = text;
    statusEl.classList.toggle("error", Boolean(isError));
    statusEl.hidden = !text;
  }

  function setState(next) {
    state = next;
    button.dataset.state = next;
    button.setAttribute("aria-pressed", String(next !== "off"));
    // On a phone "Following" alone: shorter, so the open legend beside it doesn't cover it.
    // A tap still stops it, and screen readers hear that (aria-label).
    const following = narrow.matches ? "Following" : "Following · stop";
    button.textContent = { off: "Follow me", following, paused: "Re-center" }[next];
    if (next === "following") button.setAttribute("aria-label", "Following: press to stop");
    else button.removeAttribute("aria-label");
  }
  const narrow = window.matchMedia("(max-width: 960px)"); // the phone layout (style.css)
  narrow.addEventListener("change", () => setState(state));

  // ---------- Keeping the phone screen on while following ----------
  async function keepScreenOn() {
    try {
      if (navigator.wakeLock && !wakeLock) {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => { wakeLock = null; });
      }
    } catch (_) { /* not allowed or not supported: the map still works */ }
  }
  function letScreenSleep() {
    if (wakeLock) wakeLock.release().catch(() => {});
    wakeLock = null;
  }
  // The browser drops the screen lock when the page is hidden; take it again on return.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state !== "off") keepScreenOn();
  });

  // ---------- Which way the phone faces ----------
  const COMPASS_FRESH_MS = 3000; // after this long without a compass reading, GPS may answer
  const GPS_MOVING_MPS = 0.7;    // GPS direction means nothing when standing still
  let coneAngle = null;          // degrees the cone is turned; keeps counting past 360
  let lastCompassAt = 0;

  // heading: degrees clockwise from north (0 = north, 90 = east).
  function showHeading(heading) {
    if (!Number.isFinite(heading)) return;
    const cone = dot.getElement() && dot.getElement().querySelector(".me-cone");
    if (!cone) return; // the dot isn't on the map yet
    if (coneAngle === null) {
      coneAngle = heading;
    } else {
      // Turn the short way round: from 350 to 10 is +20 degrees, not -340.
      const turn = ((heading - coneAngle) % 360 + 540) % 360 - 180;
      if (Math.abs(turn) < 2) return; // ignore compass jitter
      coneAngle += turn;
    }
    cone.style.transform = `rotate(${coneAngle}deg)`;
    cone.hidden = false;
  }

  function onCompass(event) {
    let heading = null;
    if (Number.isFinite(event.webkitCompassHeading)) {
      heading = event.webkitCompassHeading; // iPhone: already clockwise from north
    } else if (event.absolute && Number.isFinite(event.alpha)) {
      heading = 360 - event.alpha;          // Android: alpha counts the other way round
    }
    if (heading === null) return;
    // The compass reads along the top of the phone; add how far the screen itself is turned.
    const turned = (screen.orientation && screen.orientation.angle) || 0;
    lastCompassAt = Date.now();
    showHeading((heading + turned + 360) % 360);
  }

  function startCompass() {
    const Orientation = window.DeviceOrientationEvent;
    if (!Orientation) return;
    const listen = () => {
      // Android sends compass readings on "deviceorientationabsolute"; iPhone on "deviceorientation".
      window.addEventListener("deviceorientationabsolute", onCompass);
      window.addEventListener("deviceorientation", onCompass);
    };
    if (typeof Orientation.requestPermission === "function") {
      // iPhone asks the runner first, and only lets a page ask from inside a tap.
      Orientation.requestPermission()
        .then((answer) => { if (answer === "granted") listen(); })
        .catch(() => { /* refused or not possible: GPS direction is used instead */ });
    } else {
      listen();
    }
  }

  function stopCompass() {
    window.removeEventListener("deviceorientationabsolute", onCompass);
    window.removeEventListener("deviceorientation", onCompass);
    coneAngle = null;
    lastCompassAt = 0;
  }

  // ---------- Positions ----------
  function onPosition(position) {
    const { latitude: lat, longitude: lng, accuracy, heading, speed } = position.coords;
    lastPosition = [lat, lng];
    dot.setLatLng(lastPosition);
    accuracyRing.setLatLng(lastPosition).setRadius(Number.isFinite(accuracy) ? accuracy : 0);
    if (!map.hasLayer(dot)) { accuracyRing.addTo(map); dot.addTo(map); }
    // No compass (or it went quiet): use the direction of travel, when actually moving.
    if (Date.now() - lastCompassAt > COMPASS_FRESH_MS && Number.isFinite(heading) && speed > GPS_MOVING_MPS) {
      showHeading(heading);
    }
    if (state === "following") {
      map.setView(lastPosition, Math.max(map.getZoom(), FOLLOW_ZOOM), { animate: true });
    }

    const progress = routeProgress(lat, lng, window.RTB.routeCoordinates(), lastAlong);
    if (!progress) {
      showStatus("Showing where you are. Find a route to see your progress on it.");
    } else if (progress.offM > ON_ROUTE_M) {
      showStatus(`${meters(progress.offM)} from your route.`);
    } else {
      lastAlong = progress.alongM;
      showStatus(`On your route: ${km(progress.alongM)} of ${km(progress.totalM)}.`);
    }
  }

  function onError(error) {
    const reasons = {
      1: "Location is blocked for this site. Allow it in your browser's site settings " +
         "(and turn on Location for the browser in your phone's settings), then press Follow me again.",
      2: "Your location isn't available right now. Check that Location is on, and try outside.",
      3: "Still waiting for your location. It can take a moment indoors.",
    };
    showStatus(reasons[error.code] || "Could not get your location.", true);
    if (error.code === 1) stop(true); // blocked: nothing more will arrive
  }

  // ---------- Start and stop ----------
  function start() {
    if (!window.isSecureContext) {
      showStatus("Follow me needs a secure page: open this site with https://.", true);
      return;
    }
    if (!navigator.geolocation) {
      showStatus("This browser can't share its location.", true);
      return;
    }
    lastAlong = 0;
    setState("following");
    showStatus("Finding you… allow location if your browser asks.");
    startCompass(); // first: iPhone only allows its compass question straight from the tap
    watchId = navigator.geolocation.watchPosition(onPosition, onError, WATCH_OPTIONS);
    keepScreenOn();
  }

  function stop(keepMessage) {
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = null;
    lastPosition = null;
    stopCompass();
    map.removeLayer(dot);
    map.removeLayer(accuracyRing);
    letScreenSleep();
    setState("off");
    if (!keepMessage) showStatus("");
  }

  button.addEventListener("click", () => {
    if (state === "off") start();
    else if (state === "following") stop(false);
    else { // paused: centre on the runner again
      setState("following");
      if (lastPosition) map.setView(lastPosition, Math.max(map.getZoom(), FOLLOW_ZOOM), { animate: true });
    }
  });

  // Dragging the map means "let me look around": stop re-centring until asked again.
  map.on("dragstart", () => { if (state === "following") setState("paused"); });

  window.RTB.follow = { routeProgress }; // for tests
})();
