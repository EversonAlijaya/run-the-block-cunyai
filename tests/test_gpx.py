"""GPX export (rtb/gpx.py and GET /route.gpx) on the fake grid: no database, no internet."""

import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from rtb import gpx

NS = {"g": "http://www.topografix.com/GPX/1/1"}


def test_gpx_file_is_valid_gpx_11_with_the_points_in_order():
    pts = [[40.7308, -73.9973], [40.7311, -73.99812], [40.7308, -73.9973]]
    text = gpx.to_gpx(pts, name="Run the Block: A & B <loop>", description='5 vs 54 "crashes"')
    root = ET.fromstring(text.encode())
    assert root.tag == "{http://www.topografix.com/GPX/1/1}gpx" and root.get("version") == "1.1"
    trkpts = root.findall("g:trk/g:trkseg/g:trkpt", NS)
    assert [[float(p.get("lat")), float(p.get("lon"))] for p in trkpts] == pts
    assert root.find("g:trk/g:name", NS).text == "Run the Block: A & B <loop>"  # escaped, read back
    assert root.find("g:trk/g:type", NS).text == "running"
    assert root.find("g:trk/g:trkseg/g:trkpt/g:time", NS) is None  # a plan, not a recorded run


def test_gpx_needs_two_points():
    with pytest.raises(ValueError):
        gpx.to_gpx([[40.73, -73.99]], name="x")


def test_names_and_file_names():
    name = gpx.gpx_name("Washington Square Park, New York, NY", 5.17, 21)
    assert name == "Run the Block: Washington Square Park, 5.2 km, 9 PM"
    assert gpx.gpx_name("BMCC", 3.0, 0, end="Battery Park") == "Run the Block: BMCC to Battery Park, 3.0 km, 12 AM"
    assert gpx.filename(name) == "run-the-block-washington-square-park-5-2-km-9-pm.gpx"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    from rtb import api, planner
    with TestClient(api.app) as c:
        yield c
    planner._state.clear()


def test_route_gpx_endpoint_gives_the_same_loop_as_plan(client):
    params = {"lat": 40.7183, "lon": -74.0121, "km": 3, "time": "21:00", "name": "BMCC (199 Chambers St)"}
    r = client.get("/route.gpx", params=params)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/gpx+xml")
    assert 'attachment; filename="run-the-block-bmcc-199-chambers-st-' in r.headers["content-disposition"]
    root = ET.fromstring(r.content)
    pts = [[float(p.get("lat")), float(p.get("lon"))] for p in root.findall("g:trk/g:trkseg/g:trkpt", NS)]
    planned = client.get("/plan", params={k: params[k] for k in ("lat", "lon", "km", "time")}).json()
    assert pts == [[round(a, 6), round(b, 6)] for a, b in planned["route"]["coords"]]
    assert pts[0] == pytest.approx(pts[-1], abs=1e-3)  # a loop
    desc = root.find("g:metadata/g:desc", NS).text
    assert "police-reported injury crashes" in desc and "not the same as safe" in desc
    assert root.find("g:metadata/g:name", NS).text.endswith(", 9 PM")


def test_route_gpx_refuses_bad_input(client):
    assert client.get("/route.gpx", params={"lat": 40.73}).status_code == 422          # no lon
    assert client.get("/route.gpx", params={"lat": 42.35, "lon": -71.06}).status_code == 422  # Boston
    assert client.get("/route.gpx", params={"lat": 40.718, "lon": -74.012, "end_lat": 40.70}).status_code == 400
