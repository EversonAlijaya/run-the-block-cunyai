# Run the Block in ChatGPT, Claude and Gemini (MCP connector)

The route API also speaks MCP (Model Context Protocol), the standard chatbots use to call
outside tools. Anyone can add it to their chatbot and ask for routes in plain words:

> "Plan me a 5k loop from Washington Square Park tonight with fewer crash-prone streets."
> "Which streets near Union Square have the most crashes that hurt pedestrians?"

**Connector URL:** `https://route-api-production-7862de6f.up.railway.app/mcp`

No login, read-only, and no AI cost for the team: the person's own chatbot reads the request
and writes the answer; our server only runs the planner (code: `rtb/mcp_server.py`).

## The two tools

| Tool | Asks for | Returns |
|---|---|---|
| `plan_running_loop` | `start` (landmark, park or address), `distance_km` (1–13), optional `time` (HH:MM today; dark or not follows the hour and the real sunset, so for "tonight" the chatbot passes an hour such as 21:00), `prefer_parks`, `avoid_busy_roads` | Our loop and the plain shortest loop: km, minutes, main streets, injury crashes passed, streetlight complaints, violent-crime reports, risk score; the hour planned for and whether it's after sunset; a plain-English summary; both loops' paths (every turn, within about 4 m, at most 150 points each); a Google Maps walking link (approximate: Google picks its own streets between 3 points); the map link; `gpx_download`, the loop as a GPX file (from `GET /route.gpx`) for Strava, Garmin, Komoot or a watch app; data limits |
| `crash_hotspots_near` | `place`, `radius_m` (200–2000), `top` (1–20) | The streets with the most police-reported crashes that hurt a pedestrian or cyclist (past ~2 years), people hurt, violent-crime reports per street, and where on each street the most crashes are (its worst block) |

The server tells chatbots never to call a route "safe": they report "fewer reported crashes"
and the data limits, like the app.

## The map in the chat (MCP Apps)

In chatbots that support MCP Apps, the open standard for tool interfaces (Claude on the web and
desktop, ChatGPT, VS Code, Goose and others), both tools come with an interactive map right in
the conversation. Other chatbots get the same answer as text.

- **A loop:** our loop (green) over the plain shortest loop (grey dashes), the start, and three
  numbers: injury crashes on our loop, on the shortest loop, and how many fewer, with the
  distance, minutes and the hour it was planned for. The legend chips hide or show each loop.
- **Re-plan from the map:** 3 / 5 / 8 / 10 km buttons and an hour bar ("Run at 11 AM", the
  same slider as the map site: drag, let go, and the same loop is planned for that hour) ask
  the planner again (MCP `tools/call` through the chat), no new message needed. There is no
  day / after-dark switch: whether it's dark follows the hour and the real sunset. The chatbot
  is told what the person now sees (`ui/update-model-context`), so a follow-up question uses
  the new loop.
  The buttons and the bar show only where the chat lets a map call tools.
- **Hotspots:** the search circle, an orange dot on each listed street's worst block (bigger =
  more crashes), and the ranked list; click a street to zoom to it.
- **GPX ↓** (loops) downloads the loop as a GPX file, through the chat's link handling, to import into
  Strava, Garmin Connect, Komoot or a watch app; Runna can then use the route from Strava.
- **Open full map** opens the map site at the same spot; full screen where the chat offers it.
- Follows the chat's light or dark theme and its fonts; Spanish when the chat is in Spanish.

How it is built: `rtb/static/chat_map.html` (plain HTML and JavaScript, no build step) talks to
the chat over the MCP Apps bridge (JSON-RPC over `postMessage`, protocol `2026-01-26`). The
server serves it as the `ui://run-the-block/map-v1.html` resource with Leaflet 1.9.4 pasted in
(`rtb/static/vendor/`, checked against Leaflet's published SHA-256), so the page loads no
scripts from anywhere. Its only outside requests are OpenStreetMap map tiles, the one domain it
declares (`tile.openstreetmap.org`); the chat blocks everything else. Links open through the
chat (`ui/open-link`). If you change the page, bump the version in `MAP_UI`
(`rtb/mcp_server.py`): chats may keep an old copy by its address.

## Add it to your chatbot

**Claude** (claude.ai, desktop, mobile once added): Customize → Connectors → Add custom
connector → paste the URL → Add. The Free plan allows one custom connector.

**ChatGPT**: Settings → Apps → Advanced settings → turn on Developer mode, then Create app →
paste the URL (no authentication). OpenAI lists full MCP support for Business, Enterprise and
Edu; Plus and Pro can add read-only connectors, which is all this one needs (check on your
plan).

**Gemini** (gemini.google.com, US, 18+, English): add a custom app with the MCP server URL in
the Gemini web app; it then works in the Gemini mobile app too.

Then ask for a route. The first route from a part of the city nobody asked about recently
takes up to about 30 seconds (loading its streets); after that a few seconds.

## Try it without a chatbot

```python
import anyio
from mcp import Client

async def main():
    async with Client("https://route-api-production-7862de6f.up.railway.app/mcp") as c:
        r = await c.call_tool("plan_running_loop", {"start": "BMCC", "distance_km": 5})
        print(r.structured_content["summary"])

anyio.run(main)
```

Locally: `uvicorn rtb.api:app --port 8001` serves the API with `/mcp`, or
`python -m rtb.mcp_server` serves only the connector on port 8002
(`RTB_SYNTHETIC=1` for the fake grid, no database).

## How it is built

- Mounted at `/mcp` on the FastAPI route API (`rtb/api.py`), same planner and data as the app.
- Stateless JSON transport: each call stands alone, so redeploys break no sessions.
- At most `RTB_MCP_MAX_CONCURRENT` (default 2) planner calls at a time, so many chatbots at
  once can't use up the small database pool; extra calls wait up to 25 s, then get "busy, try
  again in a minute".
- A start that can't be found is an error, never a silent route from BMCC. The NYC address
  lookup answers every query with *something*, so an answer must share a name word with what
  was typed (`ai.label_matches`): "Boston Common" no longer becomes an East Harlem garden.
  The app's own geocoding uses the same check.
- DNS-rebinding protection is off on purpose: it protects servers on a person's own machine,
  and this one is public and read-only, so it would only risk rejecting real chatbots.
- `RTB_MAP_URL` sets the map link in answers (default: the Railway map); the link opens on
  the start (`?lat=…&lng=…&z=15`).
- There is no per-IP rate limit on purpose: Claude's and ChatGPT's calls come from a few shared
  servers, so a per-IP limit would throttle every user of a chatbot at once. The concurrency
  cap above protects the database instead.
