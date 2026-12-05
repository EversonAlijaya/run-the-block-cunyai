"""The public pages and domain checks the chatbot app stores need (rtb/public_pages.py)."""

import struct

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    from rtb import api, planner
    with TestClient(api.app) as c:
        yield c
    planner._state.clear()


@pytest.mark.parametrize("path, must_say", [
    ("/privacy", ["No accounts", "Railway", "GeoSearch", "makes no AI calls", "local storage"]),
    ("/terms", ["not a safe route", "as is", "OpenStreetMap"]),
    ("/support", ["/mcp", "github.com/EversonAlijaya/run-the-block-cunyai/issues"]),
])
def test_pages_are_public_html(client, path, must_say):
    response = client.get(path)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert "<script" not in response.text  # no tracking, nothing to review
    for text in must_say:
        assert text in response.text


def test_icon_is_512_png(client):
    response = client.get("/icon.png")
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", response.content[16:24]) == (512, 512)  # IHDR width, height


def test_domain_checks_answer_only_once_set(client, monkeypatch):
    assert client.get("/.well-known/openai-apps-challenge").status_code == 404
    assert client.get("/.well-known/google-connected-apps").status_code == 404
    monkeypatch.setenv("RTB_OPENAI_APPS_CHALLENGE", "abc123")
    monkeypatch.setenv("RTB_GOOGLE_CONNECTED_APPS", '{"token": "xyz"}')
    openai = client.get("/.well-known/openai-apps-challenge", follow_redirects=False)
    assert openai.status_code == 200 and openai.text == "abc123"
    assert openai.headers["content-type"].startswith("text/plain")  # plain text, not JSON
    google = client.get("/.well-known/google-connected-apps", follow_redirects=False)
    assert google.status_code == 200 and google.json() == {"token": "xyz"}


def test_mcp_still_answers_next_to_the_pages(client):
    init = client.post("/mcp", headers={"Accept": "application/json, text/event-stream",
                                        "Content-Type": "application/json"},
                       json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "t", "version": "0"}}})
    info = init.json()["result"]["serverInfo"]
    assert info["name"] == "Run the Block"
    assert info["icons"][0]["src"].endswith("/icon.png")
