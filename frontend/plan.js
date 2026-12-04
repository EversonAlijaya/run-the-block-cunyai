// Route planning: the only place that knows where routes come from.
//
//   planRoute(request) -> Promise<plan>
//
// If config.js sets planUrl, the request is POSTed there (Luigi's /plan API). Otherwise the
// demo loops in fake_plans.js are used. Both give back the same shape, documented in
// README.md ("The /plan API"), so switching to the real planner changes nothing else.
//
// request = {
//   text: "5K tonight through parks" | null,   // the "Ask in plain English" box
//   start: { address: "199 Chambers St" },     // any NYC address
//   distance_km: 5,
//   mode: "day" | "night" | "heat",
//   preferences: { avoid_busy_roads: true, prefer_parks: false, end_at_track: false },
// }

(() => { // own scope: share only through window.RTB / window.RTB_PLAN
  const DEMO_DISTANCES = [3, 5, 10];

  function planUrl() {
    const config = window.RTB_CONFIG || {};
    const url = (config.planUrl || "").trim();
    return url && !url.includes("YOUR-") ? url : null;
  }

  async function planRoute(request) {
    const url = planUrl();
    return url ? planFromApi(url, request) : planFromDemo(request);
  }

  // ---------- The real planner ----------
  async function planFromApi(url, request) {
    let response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      });
    } catch (err) {
      throw new Error(`Could not reach the route planner at ${url}.`);
    }
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      // The planner answers problems like "That address isn't in NYC" as { error: "..." }.
      throw new Error((body && body.error) || `The route planner answered HTTP ${response.status}.`);
    }
    checkPlan(body);
    return body;
  }

  function checkPlan(plan) {
    const ok = plan && plan.route && Array.isArray(plan.route.coordinates) &&
               plan.route.coordinates.length >= 2 && plan.request && plan.request.start;
    if (!ok) throw new Error("The route planner sent back a plan without a route.");
  }

  // ---------- Demo data ----------
  // Demo-only stand-in for the planner's Gemini parsing (guide Step 22): picks out a distance,
  // the time of day and "park" from the text. The real /plan does this on the server.
  function demoParse(text, request) {
    const out = { ...request, preferences: { ...request.preferences } };
    const t = text.toLowerCase();
    const dist = t.match(/(\d+(?:\.\d+)?)\s*(k|km|kilometers?|kilometres?|mi|miles?)\b/);
    if (dist) {
      const n = Number(dist[1]);
      out.distance_km = dist[2].startsWith("mi") ? Math.round(n * 1.609 * 10) / 10 : n;
    }
    if (/\b(tonight|night|dark|late|evening|after work)\b/.test(t)) out.mode = "night";
    else if (/\b(heat|hot|humid)\b/.test(t)) out.mode = "heat";
    else if (/\b(morning|daytime|lunch|afternoon)\b/.test(t)) out.mode = "day";
    if (/\bparks?\b|greenway|river/.test(t)) out.preferences.prefer_parks = true;
    if (/\btrack\b/.test(t)) out.preferences.end_at_track = true;
    return out;
  }

  async function planFromDemo(request) {
    const plans = window.RTB_FAKE_PLANS;
    if (!plans) throw new Error("fake_plans.js is missing, and no planUrl is set in config.js.");
    const asked = request.text ? demoParse(request.text, request) : request;

    const km = DEMO_DISTANCES.reduce((best, d) =>
      Math.abs(d - asked.distance_km) < Math.abs(best - asked.distance_km) ? d : best);
    const plan = structuredClone(plans[`${asked.mode}-${km}`]);

    const warnings = ["Demo route: the route planner isn't connected yet, so this is a saved example."];
    if (!/chambers|bmcc|borough of manhattan/i.test(asked.start.address || "")) {
      warnings.push("Demo routes all start at BMCC (199 Chambers St), whatever address you type.");
    }
    if (km !== asked.distance_km) {
      warnings.push(`Demo routes come in 3, 5 and 10 km only, so this is the ${km} km one.`);
    }
    if (Object.values(asked.preferences).some(Boolean)) {
      warnings.push("Demo routes don't use your preferences yet.");
    }
    plan.request = { ...plan.request, text: request.text, preferences: asked.preferences };
    plan.warnings = [...warnings, ...plan.warnings];

    await new Promise((resolve) => setTimeout(resolve, 350)); // feel like a network call
    return plan;
  }

  window.RTB_PLAN = { planRoute, isDemo: () => !planUrl() };
})();
