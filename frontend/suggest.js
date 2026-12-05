// Up to 3 suggestions under the start and end address boxes while the runner types ("chelsea mar" ->
// Chelsea Market, "199 cham" -> 199 Chambers Street). They come from NYC's own address service
// (GeoSearch autocomplete, NYC Planning Labs), the same one the planner uses, so a picked
// suggestion is found word for word when the route is planned. Nothing picked? The planner
// still searches what was typed, and asks the AI if the search can't match it (rtb/ai.py).
//
// Keyboard: arrow keys move through the list, Enter picks, Escape closes.

(() => { // own scope
  const AUTOCOMPLETE_URL = "https://geosearch.planninglabs.nyc/v2/autocomplete";
  const MIN_CHARS = 3;     // fewer letters match too much to help
  const WAIT_MS = 250;     // wait for a pause in typing: one request per pause, not per key
  const MAX_SHOWN = 3;
  // Boroughs with streets loaded (rtb/ai.py SUPPORTED_BOROUGHS). Places elsewhere in NYC are
  // shown as "Coming soon" and can't be picked.
  const READY_BOROUGHS = ["Manhattan", "Brooklyn"];

  const found = new Map(); // typed text -> suggestions, so backspacing doesn't ask again

  // "WASHINGTON SQUARE PARK, New York, NY, USA" + borough -> "Washington Square Park, Manhattan".
  // Written the way "Use my location" writes an address (ui.js); one-word names like BMCC stay.
  function placeText(props) {
    let name = (props.name || (props.label || "").split(",")[0]).trim();
    if (name === name.toUpperCase() && name.includes(" ")) {
      name = name.toLowerCase().replace(/\b[a-z]/g, (c) => c.toUpperCase());
    }
    const text = props.borough ? `${name}, ${props.borough}` : name;
    return { text, soon: Boolean(props.borough) && !READY_BOROUGHS.includes(props.borough) };
  }

  // One box and its list; each box keeps its own state.
  function attach(input, list) {
    let shown = [];          // the suggestions on screen
    let active = -1;         // the one picked out with the arrow keys, -1 for none
    let timer = null;
    let pending = null;      // the request in flight, cancelled when the runner keeps typing

    function close() {
      list.hidden = true;
      list.replaceChildren();
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      shown = [];
      active = -1;
    }

    function highlight(index) {
      active = index;
      [...list.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === index)));
      if (index >= 0) input.setAttribute("aria-activedescendant", list.children[index].id);
      else input.removeAttribute("aria-activedescendant");
    }

    function pick(index) {
      if (shown[index].soon) return; // that borough isn't loaded yet
      input.value = shown[index].text;
      close();
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function show(places) {
      // The same place can come back twice (two entrances of one building): show it once.
      const typed = input.value.trim().toLowerCase();
      const seen = new Set();
      shown = places.filter((p) => {
        const key = p.text.toLowerCase();
        if (key === typed || seen.has(key)) return false;
        seen.add(key);
        return true;
      }).slice(0, MAX_SHOWN);
      if (!shown.length) { close(); return; }
      list.replaceChildren(...shown.map((place, i) => {
        const li = document.createElement("li");
        li.id = `${list.id}-${i}`;
        li.setAttribute("role", "option");
        li.textContent = place.text; // textContent, never innerHTML: the names come from outside
        if (place.soon) {
          li.setAttribute("aria-disabled", "true");
          const tag = document.createElement("span");
          tag.className = "soon-tag";
          tag.textContent = "Coming soon";
          li.append(" ", tag);
        }
        // mousedown, not click: picking must happen before the box loses focus and closes the list.
        li.addEventListener("mousedown", (event) => { event.preventDefault(); pick(i); });
        return li;
      }));
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      highlight(-1);
    }

    async function lookUp(text) {
      const key = text.toLowerCase();
      if (found.has(key)) { show(found.get(key)); return; }
      if (pending) pending.abort();
      pending = new AbortController();
      try {
        const response = await fetch(`${AUTOCOMPLETE_URL}?text=${encodeURIComponent(text)}`,
                                     { signal: pending.signal });
        if (!response.ok) { close(); return; }
        const data = await response.json();
        const places = (data.features || []).map((f) => placeText(f.properties || {}));
        if (found.size > 200) found.clear(); // a long session: start over rather than grow
        found.set(key, places);
        if (input.value.trim().toLowerCase() === key && document.activeElement === input) show(places);
      } catch (err) {
        if (err.name !== "AbortError") close(); // offline or blocked: just no suggestions
      }
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      const text = input.value.trim();
      if (text.length < MIN_CHARS || text.length > 80) { close(); return; }
      timer = setTimeout(() => lookUp(text), WAIT_MS);
    });

    input.addEventListener("keydown", (event) => {
      if (list.hidden) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        // Down from the last one, or up from the first, goes back to the typed text (-1).
        let next = active + (event.key === "ArrowDown" ? 1 : -1);
        if (next >= shown.length) next = -1;
        if (next < -1) next = shown.length - 1;
        highlight(next);
      } else if (event.key === "Enter" && active >= 0) {
        event.preventDefault(); // pick, don't plan yet
        pick(active);
      } else if (event.key === "Escape") {
        event.stopPropagation(); // close the list, not the phone's sheet (mobile.js)
        close();
      }
    });

    input.addEventListener("blur", () => { clearTimeout(timer); close(); });
    // A planned route writes into the box: no list for that.
    document.addEventListener("rtb:planning", close);
    return close;
  }

  const closeStart = attach(document.getElementById("start"), document.getElementById("start-suggestions"));
  attach(document.getElementById("end"), document.getElementById("end-suggestions"));
  document.getElementById("use-location").addEventListener("click", closeStart);
})();
