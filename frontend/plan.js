// Route planning: calls Luigi's route API (rtb/api.py on the luigui/routing-ai branch).
//
//   planRoute(params) -> Promise<plan>
//
//   GET {planUrl}?text=...&lat=..&lon=..&km=..&mode=day|dark|heat&avoid_busy=..&prefer_parks=..
//
// Every parameter is optional; values in the query win over what the text says. The answer has
// request, route, plain_route, facts, explanation, warnings (see docs/routing-and-ai.md on his
// branch, and frontend/README.md here).

(() => { // own scope: share only through window.RTB_PLAN
  const DEFAULT_PLAN_URL = "http://localhost:8001/plan";

  function planUrl() {
    const url = ((window.RTB_CONFIG || {}).planUrl || "").trim();
    return url && !url.includes("YOUR-") ? url : DEFAULT_PLAN_URL;
  }

  // FastAPI errors are {"detail": "message"} or, for bad values, {"detail": [{msg, loc}, ...]}.
  function errorText(body, status) {
    const detail = body && body.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail.map((d) => `${(d.loc || []).slice(-1)[0] || "value"}: ${d.msg}`).join("\n");
    }
    return `The route planner answered HTTP ${status}.`;
  }

  async function planRoute(params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== null && value !== undefined && value !== "") query.set(key, String(value));
    }
    const url = planUrl();
    let response;
    try {
      response = await fetch(`${url}?${query}`);
    } catch (err) {
      throw new Error(`Could not reach the route planner at ${url}. Is it running?\n` +
                      "(on Luigi's branch: uvicorn rtb.api:app --port 8001)");
    }
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new Error(errorText(body, response.status));
    const ok = body && body.route && Array.isArray(body.route.coords) && body.route.coords.length >= 2 &&
               body.request && Array.isArray(body.request.start);
    if (!ok) throw new Error("The route planner sent back an answer without a route.");
    return body;
  }

  window.RTB_PLAN = { planRoute, planUrl };
})();
