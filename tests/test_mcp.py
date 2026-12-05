"""The MCP connector (rtb/mcp_server.py) on the fake grid from rtb.data.synthetic_city: no
database, no internet, no AI keys."""

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client

from rtb import ai, mcp_server, planner
from rtb.data import synthetic_city

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture(scope="module", autouse=True)
def fake_city():
    planner.prepare(synthetic_city())
    yield
    planner._state.clear()  # later test modules start from area mode, as in production


def run(coro_fn):
    async def go():
        async with Client(mcp_server.mcp) as client:
            return await coro_fn(client)
    return anyio.run(go)


def call(name, args):
    return run(lambda client: client.call_tool(name, args))


def test_two_read_only_tools_with_output_schemas():
    tools = {t.name: t for t in run(lambda client: client.list_tools()).tools}
    assert set(tools) == {"plan_running_loop", "crash_hotspots_near"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint and not tool.annotations.destructive_hint
        assert tool.output_schema  # chatbots get structured data, not just text


def test_plan_loop_after_dark_from_bmcc():
    result = call("plan_running_loop", {"start": "BMCC", "distance_km": 3, "time": "21:00"})
    assert not result.is_error
    out = result.structured_content
    assert out["start"]["name"].startswith("BMCC")
    assert out["after_dark"] is True and "lighting" in out["counted"]
    ours, short = out["our_loop"], out["shortest_loop"]
    assert 2.4 <= ours["km"] <= 3.6
    assert ours["injury_crashes_passed"] <= short["injury_crashes_passed"]
    assert out["fewer_injury_crashes_than_shortest"] == (
        short["injury_crashes_passed"] - ours["injury_crashes_passed"])
    assert 2 <= len(out["route_points"]) <= mcp_server.ROUTE_POINTS
    assert out["route_points"][0] == pytest.approx(out["route_points"][-1], abs=1e-3)  # a loop
    assert out["google_maps_approx"].startswith("https://www.google.com/maps/dir/?api=1")
    assert 2 <= len(out["shortest_route_points"]) <= mcp_server.ROUTE_POINTS  # drawn on the map
    assert out["open_in_run_the_block"].startswith(mcp_server.MAP_URL + "?lat=")
    # The loop as a GPX file, from the route API, for Strava, Garmin, Komoot or a watch.
    from urllib.parse import parse_qs, urlsplit
    link = urlsplit(out["gpx_download"])
    assert out["gpx_download"].startswith(mcp_server.PUBLIC_URL + "/route.gpx?")
    q = parse_qs(link.query)
    assert q["time"] == ["21:00"] and q["km"] == ["3.0"] and q["name"] == [out["start"]["name"]]
    assert float(q["lat"][0]) == pytest.approx(out["start"]["lat"]) and "prefer_parks" not in q
    assert "safe" not in out["summary"].lower().replace("unsafe", "")
    assert "not the same as safe" in out["data_limits"]


def test_daytime_plan_skips_streetlights():
    out = call("plan_running_loop", {"start": "BMCC", "distance_km": 3, "time": "12:00"}).structured_content
    assert out["after_dark"] is False and "lighting" not in out["counted"]
    assert out["hour"] == 12


def test_the_hour_decides_day_or_dark_there_is_no_switch():
    """The hour bar replaced the Day / After dark buttons: the tool takes a time, not a switch,
    and says which hour it planned for so the in-chat map's bar can show it."""
    tools = {t.name: t for t in run(lambda client: client.list_tools()).tools}
    assert "after_dark" not in tools["plan_running_loop"].input_schema["properties"]
    late = call("plan_running_loop", {"start": "BMCC", "distance_km": 3, "time": "21:40"}).structured_content
    assert late["hour"] == 22 and late["after_dark"] is True  # rounded like the map site's bar
    # A chatbot still holding the old tool list may send after_dark: it is ignored, the hour wins.
    old = call("plan_running_loop", {"start": "BMCC", "distance_km": 3, "time": "12:00", "after_dark": True})
    assert not old.is_error and old.structured_content["after_dark"] is False


def test_round_hour_matches_the_map_site():
    from datetime import datetime
    assert mcp_server._round_hour(datetime(2026, 12, 5, 9, 29)) == 9
    assert mcp_server._round_hour(datetime(2026, 12, 5, 9, 30)) == 10
    assert mcp_server._round_hour(datetime(2026, 12, 5, 23, 45)) == 0


def test_unknown_place_is_an_error_not_a_route_from_bmcc(monkeypatch):
    monkeypatch.setattr(ai, "geocode", lambda place: None)
    result = call("plan_running_loop", {"start": "Nowhere Plaza Zzz"})
    assert result.is_error
    assert "Couldn't find" in result.content[0].text


def test_place_outside_nyc_is_an_error(monkeypatch):
    def outside(place):
        raise ValueError(f"'{place}' looks like it is outside New York City.")
    monkeypatch.setattr(ai, "geocode", outside)
    result = call("crash_hotspots_near", {"place": "Boston Common"})
    assert result.is_error and "outside New York City" in result.content[0].text


def test_bad_arguments_are_refused():
    assert call("plan_running_loop", {"start": "BMCC", "distance_km": 50}).is_error
    assert call("plan_running_loop", {"start": "BMCC", "time": "25:00"}).is_error


def test_hotspots_rank_the_crash_street_first():
    out = call("crash_hotspots_near", {"place": "BMCC", "radius_m": 1500, "top": 3}).structured_content
    assert out["streets"][0]["street"] == "Danger Ave"  # the fake grid's crash street
    assert len(out["streets"]) == 3
    counts = [s["injury_crashes"] for s in out["streets"]]
    assert counts == sorted(counts, reverse=True)
    assert out["injury_crashes_within_radius"] >= sum(counts)
    place = out["place"]
    for street in out["streets"]:  # each street's hotspot, for the map, inside the radius
        dy = (street["lat"] - place["lat"]) * 110_540
        dx = (street["lon"] - place["lon"]) * 111_320 * 0.76
        assert (dx * dx + dy * dy) ** 0.5 <= 1500


def test_both_tools_come_with_the_in_chat_map():
    tools = run(lambda client: client.list_tools()).tools
    for tool in tools:
        assert tool.meta["ui"]["resourceUri"] == mcp_server.MAP_UI


def test_map_page_is_one_self_contained_mcp_app():
    contents = run(lambda client: client.read_resource(mcp_server.MAP_UI)).contents
    page = contents[0]
    assert page.mime_type == "text/html;profile=mcp-app"
    assert page.meta["ui"]["csp"] == {"resourceDomains": ["https://tile.openstreetmap.org"]}
    assert page.meta["ui"]["prefersBorder"] is True
    html = page.text
    assert html.startswith("<!doctype html>") and "Leaflet 1.9.4" in html
    assert "__LEAFLET" not in html  # both markers filled in
    assert "ui/initialize" in html and "ui/notifications/tool-result" in html
    # The hour bar re-plans; the old Day / After dark (Día / Noche) buttons are gone.
    assert 'type="range" id="hour"' in html and "Drag to plan the same loop for another hour." in html
    assert 'id="gpx"' in html and "d.gpx_download" in html  # the GPX button
    for gone in ("dayBtn", "darkBtn", "data-dark", "mode-group", "after_dark ="):
        assert gone not in html
    # Nothing loaded from elsewhere: no outside scripts, styles or fetches.
    assert "<script src" not in html and "<link" not in html and "fetch(" not in html


def test_busy_planner_says_so(monkeypatch):
    monkeypatch.setattr(mcp_server, "WAIT_S", 0.01)
    monkeypatch.setattr(mcp_server, "_slots", mcp_server.threading.BoundedSemaphore(1))
    mcp_server._slots.acquire()
    try:
        result = call("crash_hotspots_near", {"place": "BMCC"})
    finally:
        mcp_server._slots.release()
    assert result.is_error and "busy" in result.content[0].text


def test_mounted_at_mcp_on_the_route_api(monkeypatch):
    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    from rtb import api
    for _ in range(2):  # the API can start twice in one process (each test client starts it)
        with TestClient(api.app) as client:
            init = client.post("/mcp", headers=HEADERS, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "test", "version": "0"}}})
            assert init.status_code == 200
            assert init.json()["result"]["serverInfo"]["name"] == "Run the Block"
            listed = client.post("/mcp", headers={**HEADERS, "MCP-Protocol-Version": "2025-06-18"},
                                 json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            assert {t["name"] for t in listed.json()["result"]["tools"]} == {
                "plan_running_loop", "crash_hotspots_near"}
            # Hosts on this (2025) handshake still see each tool's map and can read the page.
            for tool in listed.json()["result"]["tools"]:
                assert tool["_meta"]["ui"]["resourceUri"] == mcp_server.MAP_UI
            page = client.post("/mcp", headers={**HEADERS, "MCP-Protocol-Version": "2025-06-18"},
                               json={"jsonrpc": "2.0", "id": 3, "method": "resources/read",
                                     "params": {"uri": mcp_server.MAP_UI}}).json()["result"]["contents"][0]
            assert page["mimeType"] == "text/html;profile=mcp-app" and page["_meta"]["ui"]["csp"]
            assert client.get("/health").json()["mcp"] == "/mcp"  # the API's own routes still win


@pytest.mark.parametrize("typed, label, same", [
    ("Boston Common", "HUMACAO COMM GARDEN, New York, NY, USA", False),
    ("Eiffel Tower", "FREEDOM TOWER, New York, NY, USA", False),
    ("Washington Square Park", "WASHINGTON SQUARE, New York, NY, USA", True),
    ("Prospect Park, Brooklyn", "PROSPECT PARK, Brooklyn, NY, USA", True),
    ("350 5th Ave", "350 5 AVENUE, New York, NY, USA", True),
    ("Barclays Center", "BARCLAY'S CENTER, Brooklyn, NY, USA", True),
    ("City College", "CITY COLLEGE, New York, NY, USA", True),
    ("Union Square", "7 UNION SQUARE, New York, NY, USA", True),
    ("Met Museum", "BROOKLYN MUSEUM, Brooklyn, NY, USA", False),
    ("Met Museum", "METROPOLITAN MUSEUM, New York, NY, USA", True),
])
def test_geocoder_answer_must_be_the_place_typed(typed, label, same):
    assert ai.label_matches(typed, label) is same


def test_street_names_are_readable():
    from rtb.planner import readable_streets
    names = ["Schwartz Plaza / Washington Square East; Washington Square East",
             "Washington Square South", "path", "Schwartz Plaza", None, "unnamed street",
             "Wooster Street"]
    assert readable_streets(names, 6) == ["Schwartz Plaza", "Washington Square East",
                                          "Washington Square South", "Wooster Street"]
    assert readable_streets(names, 2) == ["Schwartz Plaza", "Washington Square East"]
