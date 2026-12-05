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
| `plan_running_loop` | `start` (landmark, park or address), `distance_km` (1–13), optional `time` (HH:MM today), `after_dark`, `prefer_parks`, `avoid_busy_roads` | Our loop and the plain shortest loop: km, minutes, main streets, injury crashes passed, streetlight complaints, violent-crime reports, risk score; a plain-English summary; 40 points along the loop; a Google Maps walking link (approximate: Google picks its own streets between 3 points); the map link; data limits |
| `crash_hotspots_near` | `place`, `radius_m` (200–2000), `top` (1–20) | The streets with the most police-reported crashes that hurt a pedestrian or cyclist (past ~2 years), people hurt, and violent-crime reports per street |

The server tells chatbots never to call a route "safe": they report "fewer reported crashes"
and the data limits, like the app.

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
- `RTB_MAP_URL` sets the map link in answers (default: the Railway map).
