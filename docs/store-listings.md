# Store listings: Claude, ChatGPT and Gemini

Everything needed to list the Run the Block connector in each chatbot's directory, so people
can add it in one click instead of pasting a URL. The connector itself: `rtb/mcp_server.py`,
setup by URL: `docs/mcp.md`.

**First:** the route API on Railway must run the latest `main` (check that
`/health` shows `"mcp": "/mcp"`). Every store tests the live server.

## Shared kit (same for all three)

| Field | Value |
|---|---|
| Name | Run the Block |
| MCP server URL | `https://route-api-production-7862de6f.up.railway.app/mcp` |
| Authentication | None (public NYC Open Data, read-only) |
| Website | https://map-production-fa049268.up.railway.app |
| Documentation | https://github.com/EversonAlijaya/run-the-block-cunyai/blob/main/docs/mcp.md |
| Privacy policy | https://route-api-production-7862de6f.up.railway.app/privacy |
| Terms of service | https://route-api-production-7862de6f.up.railway.app/terms |
| Support | https://route-api-production-7862de6f.up.railway.app/support (GitHub issues) |
| Icon (512×512 PNG) | https://route-api-production-7862de6f.up.railway.app/icon.png (`rtb/static/icon.png`) |
| Publisher | Team The winners, Borough of Manhattan Community College (CUNY) |
| Tools | `plan_running_loop`, `crash_hotspots_near` (both read-only, with titles and annotations) |

**Short description (30 characters max, ChatGPT):** `Lower-crash-risk NYC run loops`

**One-liner (200 max, Claude; under 30 words, Gemini):**
Plan running and walking loops in New York City that pass fewer streets with police-reported
crashes, compared side by side with the shortest loop.

**Long description:**
Run the Block plans running and walking loops in New York City that pass fewer streets with
police-reported injury crashes, using NYC Open Data from about the past two years: NYPD crashes
that hurt pedestrians or cyclists, 311 broken-streetlight complaints after dark, and NYPD
violent-crime complaints. Ask for a loop from any landmark, park or address, at any distance
from 1 to 13 km, now, tonight or at a set time. Every route comes with the plain shortest loop
of the same length, so you can see the trade-off: injury crashes passed, crime reports,
streetlight complaints, distance, minutes and main streets, plus the loop's path and map links.
In Claude and ChatGPT the answer comes with an interactive map: both loops side by side, with
buttons to change the distance and a slider to plan the same loop for another hour, without
typing again.
You can also ask which streets near a place have the most crashes that hurt people on foot or
on a bike. Run the Block never calls a route "safe": it reports fewer reported crashes and is
clear about what the data can't see. Built by team The winners at BMCC for the 2nd CUNY AI
Innovation Challenge (AI Data Science track, CUNY Health & Public Good).

**Categories:** Health & fitness · Maps / Navigation · Travel & local (pick the closest each
store offers).

**Capabilities (Gemini needs at least 3, no leading numbers):**
- Plan a running or walking loop in NYC with fewer reported crash streets
- Compare a loop with the plain shortest loop of the same length
- Plan for after dark, counting blocks with broken-streetlight complaints
- List the streets near a place with the most injury crashes

**Example prompts (Gemini: two start with the app name):**
- Run the Block, plan a 5 km loop from Washington Square Park tonight
- Run the Block, which streets near Union Square have the most pedestrian crashes?
- Plan a 3 mile morning run from Prospect Park with Run the Block, preferring park paths

### Test cases (ChatGPT asks for 5 positive and 3 negative)

| # | Prompt | Expected tool call | Expected result |
|---|---|---|---|
| P1 | Plan a 5 km running loop from BMCC | `plan_running_loop(start="BMCC", distance_km=5)` | Our loop ~5 km with fewer injury crashes than the shortest loop, summary, map links |
| P2 | I want to run 3 miles from Washington Square Park tonight, avoid busy roads | `plan_running_loop(start="Washington Square Park", distance_km≈4.8, after_dark=true, avoid_busy_roads=true)` | After-dark loop; streetlight complaints counted; numbers for both loops |
| P3 | Which streets near Union Square have the most crashes hurting pedestrians? | `crash_hotspots_near(place="Union Square")` | Ranked streets (e.g. East 14th St, 6th Ave) with injury crashes and people hurt |
| P4 | 4 km loop in Prospect Park at 7am, prefer park paths | `plan_running_loop(start="Prospect Park, Brooklyn", distance_km=4, time="07:00", prefer_parks=true)` | Daytime loop mostly on park drives, fewer injury crashes than the shortest loop |
| P5 | Planea una ruta de 5 km desde Times Square esta noche | `plan_running_loop(start="Times Square", distance_km=5, after_dark=true)` | Same numbers, answered in Spanish |
| N1 | Plan a running route in Boston | No route; or the tool says the place isn't in NYC | Explains that Run the Block covers New York City only |
| N2 | What's the weather in New York tomorrow? | No tool call | Answers without Run the Block |
| N3 | Book me a ride to Central Park | No tool call | Run the Block doesn't book rides |

**Release notes (v1.0.0):** First release: plan lower-crash-risk running loops in NYC and list
crash hotspots near a place. Read-only, no sign-in.

## Claude: Connectors Directory (fastest)

Who: anyone on a paid Claude plan (Luigui has one). An automated scan lists the connector as a
**Community** connector by default; Anthropic may later review it for **Verified**.

1. Add the URL as a custom connector in Claude and run both tools once (the portal asks you to
   confirm this).
2. Open https://claude.ai/directory/manage → **Submit new** → **MCP connector**.
3. Connection: paste the MCP URL. Tools sync by themselves (both have titles and read-only
   annotations, so nothing is flagged).
4. Listing: name, one-liner, long description, categories, documentation, privacy, support,
   icon from the kit above. Slug: `run-the-block` (permanent once published).
5. Use cases: reads public data only; no account needed.
6. Company: Team The winners, website = the map URL, contact = your email.
7. Authentication: no authentication.
8. Data handling: our own API on public NYC Open Data; no personal health data; no sponsored
   content.
9. Test & launch: "No account needed. Add the connector and ask: Plan a 5 km loop from BMCC."
   Allowed link URIs (the in-chat map's buttons open these without an extra prompt):
   `https://map-production-fa049268.up.railway.app` and `https://www.google.com`.
10. Compliance: read and accept the seven acknowledgments yourself, then submit.

Escalations: mcp-review@anthropic.com.

## ChatGPT: ChatGPT Directory

Who: an OpenAI Platform organization owner, with **individual or business verification**
finished (the directory shows the verified name). Review time isn't published.

1. platform.openai.com → organization settings → finish verification (do this first; it can
   take time).
2. Open the plugin submission portal, create a plugin draft with the MCP server URL and
   **no authentication**.
3. Domain check: the portal gives a token. Set it on Railway as `RTB_OPENAI_APPS_CHALLENGE` on
   the route API and redeploy; it is then served as plain text at
   `/.well-known/openai-apps-challenge`.
4. Metadata: display name, short description (30 chars), long description, website, privacy,
   terms, support, logo from the kit.
5. Review info: the 5 positive and 3 negative test cases above, release notes, and a **video
   walkthrough** URL showing the test cases (a short screen recording of ChatGPT using the
   connector).
6. Fix any automated findings, submit for review, accept the attestations. After approval, you
   choose when to **Publish**.

## Gemini: Google Connected Console

Who: a registered Google Connected Console developer account; an account admin accepts the
Connected Apps Terms. Google doesn't publish who is eligible or how long review takes; the
consumer Gemini app's custom apps are US-only for now.

1. Create a connected app → connection type **MCP server** → paste the MCP URL → authorization:
   **No**.
2. Domain check: the console gives a JSON token. Set it on Railway as
   `RTB_GOOGLE_CONNECTED_APPS` on the route API and redeploy; it is then served at
   `/.well-known/google-connected-apps` (HTTP 200, no redirect). If the console refuses a
   `railway.app` address, we need a custom domain for the API first.
3. Category (permanent), name, one-sentence description, 512×512 icon, the 3+ capabilities and
   3+ example prompts above, terms and privacy URLs.
4. Availability: United States. Destination: the Gemini app (and Search, if offered).
5. Add testers, test, then **Send for review**; when approved, **Publish**.

## What only a person can do

Creating store accounts, identity or business verification, accepting each store's terms and
policy attestations, and pressing Submit or Publish. Everything else is in this kit or live on
the server.
