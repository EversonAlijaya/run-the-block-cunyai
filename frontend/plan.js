// Route planning: POSTs to Luigi's route API (rtb/api.py, branch luigui/routing-ai).
//
//   planRoute(request) -> Promise<plan>
//
// request = {
//   text: "5K tonight through parks" | null,   // the "Ask in plain English" box; wins over the form
//   start: { address: "BMCC (199 Chambers St)" },
//   distance_km: 5,
//   mode: "day" | "night" | "heat",
//   preferences: { avoid_busy_roads: false, prefer_parks: false, end_at_track: false },
// }
// The answer (request, route, shortest, comparison, explanation, warnings) is described in
// frontend/README.md, "The /plan API". Problems come back as { "error": "..." }.

(() => { // own scope: share only through window.RTB_PLAN
  const DEFAULT_PLAN_URL = "http://localhost:8001/plan";

  function planUrl() {
    const url = ((window.RTB_CONFIG || {}).planUrl || "").trim();
    return url && !url.includes("YOUR-") ? url : DEFAULT_PLAN_URL;
  }

  async function planRoute(request) {
    const url = planUrl();
    let response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      });
    } catch (err) {
      throw new Error(`Could not reach the route planner at ${url}. Is it running?\n` +
                      "(on Luigi's branch: uvicorn rtb.api:app --port 8001)");
    }
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = body && (body.error || (typeof body.detail === "string" && body.detail));
      throw new Error(detail || `The route planner answered HTTP ${response.status}.`);
    }
    const ok = body && body.route && Array.isArray(body.route.coordinates) &&
               body.route.coordinates.length >= 2 && body.request && body.request.start;
    if (!ok) throw new Error("The route planner sent back an answer without a route.");
    return body;
  }

  window.RTB_PLAN = { planRoute, planUrl };
})();
