"""Public pages the chatbot app stores require, served by the route API next to /mcp.

    /privacy, /terms, /support    plain HTML, no scripts, no cookies
    /icon.png                     the 512x512 app icon (rtb/static/icon.svg is its source)
    /.well-known/openai-apps-challenge    ChatGPT directory domain check (plain text token)
    /.well-known/google-connected-apps    Gemini Connected Console domain check (JSON token)

The two tokens come from each store's console when you start a submission. Set them as Railway
variables on the route API (RTB_OPENAI_APPS_CHALLENGE, RTB_GOOGLE_CONNECTED_APPS) and redeploy;
until then those addresses answer 404. docs/store-listings.md has the whole submission kit.

Keep the privacy policy true: if the app starts collecting or sharing something new, update
the policy and its date in the same change.
"""

from __future__ import annotations

import html
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response

router = APIRouter(include_in_schema=False)

EFFECTIVE = "December 5, 2026"
REPO = "https://github.com/EversonAlijaya/run-the-block-cunyai"
ISSUES = f"{REPO}/issues"
MAP_URL = os.getenv("RTB_MAP_URL", "https://map-production-fa049268.up.railway.app")
PUBLIC_URL = os.getenv("RTB_PUBLIC_URL", "https://route-api-production-7862de6f.up.railway.app")
ICON = Path(__file__).parent / "static" / "icon.png"
TEAM = "Mamadou Bah, Everson Alijaya, Behruz Tolibov and Luigui Sánchez Soca"

STYLE = """
body{margin:0;font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1d2329;background:#f4f6f8}
header{background:#141A1F;color:#fff;padding:18px 0}
header .wrap{display:flex;align-items:center;gap:12px}
header img{width:40px;height:40px;border-radius:9px}
header a{color:#fff;text-decoration:none;font-weight:700;font-size:20px;white-space:nowrap}
code{word-break:break-all}
nav{margin-left:auto;display:flex;gap:16px;font-size:15px}
nav a{font-weight:400;font-size:15px;opacity:.85}
.wrap{max-width:760px;margin:0 auto;padding:0 20px}
main{background:#fff;margin:24px auto;border-radius:10px;padding:8px 28px 24px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
h1{font-size:28px;margin:20px 0 4px} h2{font-size:19px;margin:26px 0 6px}
.date{color:#5f6b76;margin:0 0 12px} a{color:#0B7A55}
footer{color:#5f6b76;font-size:14px;padding:4px 0 28px;text-align:center}
@media (prefers-color-scheme: dark){body{background:#0b0f12;color:#e6e9ec}main{background:#161c21;box-shadow:none}
.date,footer{color:#9aa5af}a{color:#3ddc97}}
"""


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · Run the Block</title>
<link rel="icon" href="/icon.png"><style>{STYLE}</style></head>
<body><header><div class="wrap"><img src="/icon.png" alt=""><a href="{MAP_URL}">Run the Block</a>
<nav><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/support">Support</a></nav></div></header>
<main class="wrap">{body}</main>
<footer>Run the Block · a student project by team The winners (BMCC, CUNY) ·
<a href="{REPO}">source code</a></footer></body></html>""")


@router.get("/privacy")
def privacy() -> HTMLResponse:
    return _page("Privacy policy", f"""
<h1>Privacy policy</h1><p class="date">Effective {EFFECTIVE}</p>
<p>Run the Block is a free student project by team The winners ({TEAM}) at the Borough of
Manhattan Community College, made for the 2nd CUNY AI Innovation Challenge. It plans running
and walking loops in New York City that pass fewer streets with police-reported crashes. This
policy covers the <a href="{MAP_URL}">map website</a>, the route API, and the Run the Block
connector for ChatGPT, Claude and Gemini (<code>{PUBLIC_URL}/mcp</code>).</p>

<h2>No accounts, no tracking</h2>
<p>We don't ask for your name, email, phone number or a login. We don't use cookies, ads or
analytics, and we don't sell or share data for advertising.</p>

<h2>What we receive</h2>
<ul>
<li><b>When you plan a route on the website:</b> the start place you choose (typed, or found
from your location if you ask), the distance, the time and mode, your preferences, and anything
you type in the request box.</li>
<li><b>Through the chatbot connector:</b> only what your chatbot sends to our tools: a place, a
distance, a time and preferences. Your chatbot decides what to send. We don't receive your
conversation. The connector's map inside the chat asks our tool for a new route the same way
when you press its distance or day / after-dark buttons.</li>
<li><b>Like any website:</b> our hosting provider sees your IP address and the time and address
of each request.</li>
</ul>
<p>We use this only to plan the route and send it back to you.</p>

<h2>Who else processes it</h2>
<ul>
<li><b>Railway</b> (hosting) runs the website and the API, and keeps request logs with IP
addresses and the web addresses requested. For some requests that address can include text you
typed.</li>
<li><b>NYC Planning Labs GeoSearch</b> (geosearch.planninglabs.nyc) turns place names into map
points. If you choose "use my location" on the website, your browser sends your position there
once to find the nearest address.</li>
<li><b>Google Gemini or OpenAI</b>: on the website only, what you type, your start place and the
route's numbers may be sent to one of them to read your request and write the explanation. The
chatbot connector makes no AI calls of its own.</li>
<li><b>Supabase</b> stores the public NYC Open Data the app uses (crashes, 311 streetlight
complaints, NYPD crime complaints, streets). The website's map layers load it straight from
your browser. Your route requests are not stored there.</li>
<li><b>OpenStreetMap</b> (map tiles) and <b>unpkg</b> (map software): your browser loads these
directly when you open the website. The connector's map inside Claude, ChatGPT and other
chatbots loads OpenStreetMap tiles the same way; its map software comes from our server.</li>
</ul>

<h2>Your location</h2>
<p>"Follow me" uses your device's location only inside your browser, to show where you are on
the map. It is not sent to us. "Use my location" sends your position to NYC GeoSearch once, as
above. Both need your permission in the browser.</p>

<h2>Stored on your device</h2>
<p>The website remembers your light or dark choice in your browser's local storage. Nothing
else.</p>

<h2>How long we keep it</h2>
<p>We don't keep your route requests in a database. Hosting logs are kept only as long as
Railway retains them, and we don't copy them anywhere else.</p>

<h2>Children</h2>
<p>Run the Block is not directed at children under 13.</p>

<h2>Changes and contact</h2>
<p>If this policy changes, we update this page and its date. Questions or requests:
<a href="{ISSUES}">open an issue on GitHub</a>.</p>""")


@router.get("/terms")
def terms() -> HTMLResponse:
    return _page("Terms of use", f"""
<h1>Terms of use</h1><p class="date">Effective {EFFECTIVE}</p>
<p>Run the Block is a free student project by team The winners at the Borough of Manhattan
Community College, made for the 2nd CUNY AI Innovation Challenge. It is not an official CUNY
service. By using the website, the API or the chatbot connector you agree to these terms.</p>

<h2>What it does, and what it can't do</h2>
<p>Run the Block suggests running and walking loops that pass fewer streets with
<b>police-reported</b> crashes, based on public data from about the past two years. Crashes
nobody reported are missing, and the app can't see current conditions: construction, weather,
traffic, lighting or crime right now. A route with fewer reported crashes is not a safe route,
and nothing here is safety advice.</p>

<h2>Your responsibility</h2>
<p>Use your own judgment. Follow traffic laws and signals, watch for traffic, and decide for
yourself whether and where to run or walk.</p>

<h2>No warranty</h2>
<p>The service is provided "as is", without warranties of any kind. Routes, counts and
explanations may be wrong, incomplete or unavailable, and the service may change or stop at any
time.</p>

<h2>Limitation of liability</h2>
<p>To the fullest extent the law allows, the team members are not liable for any injury, loss
or damage from using the service or relying on its routes.</p>

<h2>Fair use</h2>
<p>Don't overload, attack or scrape the service at scale. We may limit or block requests that
do.</p>

<h2>Data and credits</h2>
<p>Crash, 311 and crime data: <a href="https://opendata.cityofnewyork.us">NYC Open Data</a>.
Streets and map tiles: &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap
contributors</a>. Place search: NYC Planning Labs GeoSearch.</p>

<h2>Contact</h2>
<p><a href="{ISSUES}">Open an issue on GitHub</a>. Privacy: see the
<a href="/privacy">privacy policy</a>.</p>""")


@router.get("/support")
def support() -> HTMLResponse:
    return _page("Support", f"""
<h1>Support</h1>
<p>Run the Block plans running and walking loops in New York City that pass fewer streets with
police-reported crashes.</p>
<h2>Get help or report a problem</h2>
<p><a href="{ISSUES}">Open an issue on GitHub</a> with what you asked for, what happened, and
the time.</p>
<h2>Use it</h2>
<ul>
<li><b>Website:</b> <a href="{MAP_URL}">{MAP_URL.removeprefix("https://")}</a></li>
<li><b>In ChatGPT, Claude or Gemini:</b> add the connector
<code>{PUBLIC_URL}/mcp</code> (<a href="{REPO}/blob/main/docs/mcp.md">setup guide</a>), then
ask, for example, "Plan a 5 km run from Washington Square Park tonight".</li>
<li><b>Service status:</b> <a href="/health">/health</a></li>
</ul>
<h2>Team</h2>
<p>Team The winners, Borough of Manhattan Community College (CUNY): {TEAM}.</p>""")


@router.get("/icon.png")
def icon() -> FileResponse:
    return FileResponse(ICON, media_type="image/png")


@router.get("/.well-known/openai-apps-challenge")
def openai_apps_challenge() -> PlainTextResponse:
    token = os.getenv("RTB_OPENAI_APPS_CHALLENGE", "").strip()
    if not token:
        raise HTTPException(404, "Not set")
    return PlainTextResponse(token)


@router.get("/.well-known/google-connected-apps")
def google_connected_apps() -> Response:
    token = os.getenv("RTB_GOOGLE_CONNECTED_APPS", "").strip()
    if not token:
        raise HTTPException(404, "Not set")
    return Response(token, media_type="application/json")
