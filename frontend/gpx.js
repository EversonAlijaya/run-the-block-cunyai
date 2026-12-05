// "Download GPX" under each route: the route on screen as a GPX file for Strava, Garmin
// Connect, Komoot or a watch app (Runna has no API, but it can use a route saved in Strava).
// Written here in the browser from the plan, in the same format as the route API's
// GET /route.gpx (rtb/gpx.py), which the chatbot connector links to.
//
// Listens: rtb:route (ui.js), a route is on screen (event.detail is the plan, or the route
// option the runner picked).

(() => {
  const box = document.getElementById("export-run");
  if (!box) return;
  const download = document.getElementById("gpx-download");
  const share = document.getElementById("gpx-share");
  let shown = null;

  const xml = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" }[c]));
  const place = (name) => String(name || "").split(",")[0].trim().slice(0, 70);

  function nycHour(iso) {  // rounded like the time slider: 9:57 PM -> 10 PM
    const d = new Date(iso || "");
    if (Number.isNaN(d.getTime())) return null;
    const [h, m] = d.toLocaleTimeString("en-US", { timeZone: "America/New_York", hourCycle: "h23",
      hour: "2-digit", minute: "2-digit" }).split(":").map(Number);
    return (h + (m >= 30 ? 1 : 0)) % 24;
  }

  // "Run the Block: Washington Square Park, 5.2 km, 9 PM" (or "A to B, 3.1 km, 9 PM").
  function title(plan) {
    const req = plan.request || {};
    let where = place(req.start && req.start.address) || "My start";
    if (req.end && req.end.address) where += ` to ${place(req.end.address) || "the end"}`;
    const km = ((plan.route.length_m || 0) / 1000).toFixed(1);
    const h = nycHour(req.time);
    return `Run the Block: ${where}, ${km} km${h === null ? "" : `, ${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`}`;
  }

  function gpxText(plan) {
    const name = title(plan);
    const route = plan.route, short = plan.shortest;
    const kind = plan.request && plan.request.end ? "route" : "loop";
    let desc = `${route.crashes_passed} police-reported injury crashes on these streets`;
    if (short) desc += `, against ${short.crashes_passed} on the plain shortest ${kind}`;
    desc += ". Planned with NYC Open Data. Fewer reported crashes is not the same as safe.";
    const pts = route.coordinates.map(([lat, lon]) =>
      `      <trkpt lat="${Number(lat).toFixed(6)}" lon="${Number(lon).toFixed(6)}"/>`).join("\n");
    return '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<gpx version="1.1" creator="Run the Block (CUNY AI Innovation Challenge, BMCC)"\n' +
      '     xmlns="http://www.topografix.com/GPX/1/1"\n' +
      '     xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n' +
      '     xsi:schemaLocation="http://www.topografix.com/GPX/1/1 http://www.topografix.com/GPX/1/1/gpx.xsd">\n' +
      `  <metadata>\n    <name>${xml(name)}</name>\n    <desc>${xml(desc)}</desc>\n` +
      `    <link href="${xml(location.origin + location.pathname)}"><text>Run the Block</text></link>\n  </metadata>\n` +
      `  <trk>\n    <name>${xml(name)}</name>\n    <desc>${xml(desc)}</desc>\n    <type>running</type>\n` +
      `    <trkseg>\n${pts}\n    </trkseg>\n  </trk>\n</gpx>\n`;
  }

  function file(plan) {
    const name = title(plan);
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80) || "run-the-block";
    return new File([gpxText(plan)], `${slug}.gpx`, { type: "application/gpx+xml" });
  }

  download.addEventListener("click", () => {
    if (!shown) return;
    const f = file(shown);
    const url = URL.createObjectURL(f);
    const a = document.createElement("a");
    a.href = url;
    a.download = f.name;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  });

  // Phones (and some computers) can hand the file straight to an app: the share sheet.
  share.addEventListener("click", async () => {
    if (!shown) return;
    const f = file(shown);
    try {
      await navigator.share({ files: [f], title: f.name.replace(/\.gpx$/, "") });
    } catch (err) {
      if (err && err.name !== "AbortError") download.click();  // no share sheet after all
    }
  });

  document.addEventListener("rtb:route", (event) => {
    shown = event.detail && event.detail.route && (event.detail.route.coordinates || []).length > 1
      ? event.detail : null;
    box.hidden = !shown;
    let canShare = false;
    try {
      canShare = !!(shown && navigator.canShare && navigator.canShare({ files: [file(shown)] }));
    } catch (_) { canShare = false; }
    share.hidden = !canShare;
  });
})();
