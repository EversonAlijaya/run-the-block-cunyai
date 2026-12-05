"""Run with:  python -m pytest -q
Uses the fake grid from rtb.data.synthetic_city, so it needs no database and no internet."""

import json
import re
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from rtb import ai
from rtb.data import CityData, synthetic_city
from rtb.planner import plan, prepare
from rtb.risk import RiskModel, holdout_report
from rtb.router import StreetGraph, plan_loop
from rtb.sun import NYC_TZ, is_dark


@pytest.fixture(scope="module")
def city():
    return synthetic_city()


@pytest.fixture(scope="module")
def model(city):
    return RiskModel().fit(city)


def mean_risk_of(model, city, name, hour, dark):
    seg = city.segments.set_index("segment_id")
    return model.risk(hour, dark)[seg["name"] == name].mean()


# ---------- sun ----------
@pytest.mark.parametrize("hhmm, dark", [("12:00", False), ("07:00", False), ("17:30", True),
                                        ("21:00", True), ("05:00", True)])
def test_dark_in_december(hhmm, dark):
    h, m = map(int, hhmm.split(":"))
    assert is_dark(datetime(2026, 12, 4, h, m, tzinfo=NYC_TZ)) is dark


def test_light_on_july_evening():
    assert not is_dark(datetime(2026, 7, 15, 20, 0, tzinfo=NYC_TZ))


# ---------- risk model ----------
def test_dangerous_streets_rank_high(model, city):
    assert mean_risk_of(model, city, "Danger Ave", 21, False) > 3
    assert mean_risk_of(model, city, "Avenue 2", 21, False) < 2


def test_risk_changes_with_hour(model, city):
    assert mean_risk_of(model, city, "Morning St", 8, False) > 2 * mean_risk_of(model, city, "Morning St", 2, False)
    assert mean_risk_of(model, city, "Danger Ave", 21, False) > mean_risk_of(model, city, "Danger Ave", 8, False)


def test_streetlights_only_count_after_dark(model, city):
    day = mean_risk_of(model, city, "Dark St", 21, dark=False)
    night = mean_risk_of(model, city, "Dark St", 21, dark=True)
    assert night - day > 2


def test_shrinkage_tames_tiny_blocks(city):
    """One crash on a very short block must not make it the riskiest block."""
    import pandas as pd

    c = synthetic_city()
    short = c.segments.iloc[[0]].copy()
    short["segment_id"], short["u"], short["v"], short["length_m"] = "1-2-0", 1, 2, 5.0
    c.segments = pd.concat([c.segments, short], ignore_index=True)
    one = c.crashes.iloc[[0]].copy()
    one["segment_id"], one["collision_id"] = "1-2-0", "extra"
    c.crashes = pd.concat([c.crashes, one], ignore_index=True)
    m = RiskModel().fit(c)
    assert m.allday_index["1-2-0"] < m.allday_index.max()


def test_park_paths_are_carfree_by_day(model, city):
    assert mean_risk_of(model, city, "Park Path", 12, False) < 0.5


def test_holdout_report_runs(city):
    report = holdout_report(city, "2026-09-01")
    captured = report["share_of_future_people_hurt_captured"]
    assert captured["risk model (shrunk rate per 100 m)"] > captured["random blocks (expected)"]


# ---------- router ----------
def test_loop_is_a_loop_of_the_right_length(model, city):
    g = StreetGraph(city)
    route, _ = plan_loop(g, 40.7160, -74.0120, 1600, model.risk(12, False))
    assert abs(route.length_m / 1600 - 1) < 0.15
    assert route.coords[0] == pytest.approx(route.coords[-1], abs=1e-6)


def test_safe_loop_is_lower_risk_than_plain(model, city):
    g = StreetGraph(city)
    risk = model.risk(21, True)
    safe, _ = plan_loop(g, 40.7160, -74.0120, 2000, risk, safety=1.0)
    plain, _ = plan_loop(g, 40.7160, -74.0120, 2000, risk, safety=0.0)
    assert safe.mean_risk < plain.mean_risk


# ---------- AI layer (rules only, no key needed) ----------
NOW = datetime(2026, 12, 4, 13, 0, tzinfo=NYC_TZ)


@pytest.mark.parametrize("text, km, hhmm, avoid", [
    ("4 mile loop from BMCC tonight, avoid busy roads", 6.44, "21:00", True),
    ("5k at 7am", 5.0, "07:00", False),
    ("2.5 miles at 6:30 pm", 4.02, "18:30", False),
    ("corre 3 millas esta noche", 4.83, "21:00", False),
    ("quick run", 5.0, "13:00", False),   # guide default: 5 km, now
])
def test_rules_parser(text, km, hhmm, avoid, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    req = ai.parse_request(text, now=NOW, use_geocoder=False)
    assert req.km == pytest.approx(km, abs=0.02)
    assert req.when.strftime("%H:%M") == hhmm
    assert req.avoid_busy is avoid


def test_distance_is_clamped(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    req = ai.parse_request("26 mile marathon loop", now=NOW, use_geocoder=False)
    assert req.miles == ai.MAX_MILES and req.notes


def test_bad_llm_answer_falls_back(monkeypatch):
    monkeypatch.setattr(ai, "_llm_json", lambda *a: ({"distance_km": "lots", "time_24h": "late"}, "gemini"))
    req = ai.parse_request("3 miles at 8pm", now=NOW, use_geocoder=False)
    assert req.miles == pytest.approx(3.0, abs=0.01)
    assert req.when.hour == 20


# ---------- whole pipeline ----------
def test_plan_end_to_end(city, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    prepare(city)
    result = plan("1.5 mile loop from BMCC tonight")
    assert result["request"]["dark"] is True
    assert result["route"]["geojson"]["features"]
    assert result["route"]["mean_risk"] <= result["plain_route"]["mean_risk"]
    assert "safe" not in result["explanation"].lower().replace("safety", "")


@pytest.fixture(autouse=True)
def _no_resting_providers():
    """Each test starts with every AI provider available again."""
    ai._down_until.clear()
    yield
    ai._down_until.clear()


def test_failover_to_next_provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("OPENROUTER_API_KEY", "y")
    monkeypatch.setenv("OPENROUTER_MODEL", "some/model")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)

    def fake_call(p, system, user):
        if p == "gemini":
            raise RuntimeError("429 quota exceeded")
        return '{"distance_km": 4, "time_24h": "06:15", "day": "today", "avoid_busy_roads": true}'

    monkeypatch.setattr(ai, "_call", fake_call)
    req = ai.parse_request("anything", now=NOW, use_geocoder=False)
    assert req.parsed_by == "openrouter" and req.km == pytest.approx(4) and req.when.strftime("%H:%M") == "06:15"


def test_openrouter_needs_a_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "y")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert ai.providers() == []


def test_claude_reply_is_parsed(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"content": [{"type": "text", "text": 'Here you go: {"distance_km": 3, '
                                 '"time_24h": "21:00", "day": "today", "avoid_busy_roads": false}'}]}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResponse())
    req = ai.parse_request("3 km tonight", now=NOW, use_geocoder=False)
    assert req.parsed_by == "anthropic" and req.km == pytest.approx(3) and req.when.hour == 21


# ---------- loading the team's tables ----------
def test_segment_id_split():
    from rtb.data import split_segment_id
    out = split_segment_id(pd.DataFrame({"segment_id": ["42-4242-0", "7-9-1"]}))
    assert out[["u", "v", "key"]].values.tolist() == [[42, 4242, 0], [7, 9, 1]]


def test_borough_setting(monkeypatch):
    from rtb.data import boroughs_setting
    monkeypatch.setenv("RTB_BOROUGHS", "manhattan, Bronx")
    assert boroughs_setting() == ["Manhattan", "The Bronx"]
    monkeypatch.setenv("RTB_BOROUGHS", "all")
    assert boroughs_setting() is None
    monkeypatch.setenv("RTB_BOROUGHS", "Jersey City")
    with pytest.raises(RuntimeError):
        boroughs_setting()


def test_midnight_means_unknown_time():
    from rtb.risk import _hours
    h = _hours(pd.Series(["00:00:00", "21:30:00", None]))
    assert np.isnan(h[0]) and h[1] == 21.5 and np.isnan(h[2])


# ---------- web API ----------
def test_api_plans_a_route(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    from rtb.api import app

    with TestClient(app) as client:
        assert client.get("/health").json()["ok"] is True
        r = client.get("/plan", params={"text": "2 km from BMCC", "time": "21:00", "prefer_parks": "true"})
        assert r.status_code == 200
        body = r.json()
        assert body["request"]["dark"] is True and body["route"]["coords"]
        assert client.get("/plan", params={"lat": 40.718}).status_code == 400
        assert client.get("/plan", params={"km": 50}).status_code == 422
        assert client.get("/plan", params={"mode": "night"}).status_code == 422
        assert client.get("/plan", params={"lat": 40.60, "lon": -73.95}).status_code == 422


# ---------- guide Steps 16-22 ----------
def test_geocoding_finds_and_rejects(monkeypatch):
    class R:
        def __init__(self, coords, label):
            self.coords, self.label = coords, label

        def raise_for_status(self):
            pass

        def json(self):
            return {"features": [{"geometry": {"coordinates": self.coords},
                                  "properties": {"label": self.label}}]}

    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setattr(ai.requests, "get", lambda *a, **k: R([-73.9973, 40.7308], "Washington Square Park, Manhattan"))
    req = ai.parse_request("5k loop from washington square park tonight", now=NOW)
    assert req.start_name.startswith("Washington Square") and req.lat == pytest.approx(40.7308)
    monkeypatch.setattr(ai.requests, "get", lambda *a, **k: R([-71.06, 42.36], "Boston"))
    with pytest.raises(ValueError, match="outside New York City"):
        ai.parse_request("run from boston common", now=NOW)


class _Search:
    """A stand-in for NYC GeoSearch: query text -> list of (label, lat, lon); records queries."""
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def __call__(self, url, params=None, **kw):
        self.asked.append(params["text"])
        found = self.answers.get(params["text"], [])

        class R:
            def raise_for_status(self):
                pass

            def json(self):  # an answer may carry a borough as a 4th item
                return {"features": [{"geometry": {"coordinates": [f[2], f[1]]},
                                      "properties": {"label": f[0], **({"borough": f[3]} if len(f) > 3 else {})}}
                                     for f in found]}
        return R()


NORTH_THIRD = ("13 NORTH THIRD STREET, Brooklyn, NY, USA", 40.7187, -73.9649)
THIRD_AVE = ("75 3 AVENUE, New York, NY, USA", 40.7318, -73.9884)


def test_ai_finds_a_nickname_the_address_search_gets_wrong(monkeypatch):
    # GeoSearch answers "nyu third north" with North Third Street in Brooklyn (only "third"
    # matches); the AI knows it as 75 3rd Avenue, which GeoSearch then finds.
    ai._found_before.clear()
    search = _Search({"nyu third north": [NORTH_THIRD], "75 3rd Avenue, Manhattan": [THIRD_AVE]})
    monkeypatch.setattr(ai.requests, "get", search)
    calls = []
    def fake_llm(system, user):
        calls.append(user)
        return {"name": "NYU Third Avenue North", "address": "75 3rd Avenue, Manhattan"}, "gemini"
    monkeypatch.setattr(ai, "_llm_json", fake_llm)
    label, lat, lon = ai.geocode("nyu third north")
    assert label == "NYU Third Avenue North (75 3 Avenue)" and lat == pytest.approx(40.7318)
    # Re-planning sends the label (or the same words) back: no new AI call, no new search.
    asked = len(search.asked)
    assert ai.geocode(label)[1:] == (lat, lon) and ai.geocode("NYU third  north")[1:] == (lat, lon)
    assert calls == ["nyu third north"] and len(search.asked) == asked


def test_ai_is_not_asked_when_the_search_already_has_every_word(monkeypatch):
    ai._found_before.clear()
    monkeypatch.setattr(ai.requests, "get", _Search({"75 3rd avenue": [THIRD_AVE]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: pytest.fail("the AI was asked"))
    assert ai.geocode("75 3rd avenue")[0].startswith("75 3 Avenue")


@pytest.mark.parametrize("answer", [
    {"name": None, "address": None},                          # not sure
    {"name": "Somewhere", "address": "1 Main St, Boston"},    # its address is outside NYC
    None,                                                     # no AI answered
])
def test_unsure_or_wrong_ai_keeps_the_search_answer(monkeypatch, answer):
    ai._found_before.clear()
    monkeypatch.setattr(ai.requests, "get", _Search({
        "nyu third north": [NORTH_THIRD], "1 Main St, Boston": [("1 MAIN STREET, Boston, MA", 42.36, -71.06)]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: (answer, "gemini" if answer else "rules"))
    assert ai.geocode("nyu third north")[0].startswith("13 North Third Street")


def test_no_ai_lookup_when_ai_is_off(monkeypatch):
    ai._found_before.clear()
    monkeypatch.setattr(ai.requests, "get", _Search({"nyu third north": [NORTH_THIRD]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: pytest.fail("the AI was asked"))
    assert ai.geocode("nyu third north", use_llm=False)[0].startswith("13 North Third Street")


def _ai_says(monkeypatch, answer):
    calls = []
    def fake_llm(system, user):
        calls.append(user)
        return answer, "gemini"
    monkeypatch.setattr(ai, "_llm_json", fake_llm)
    return calls


@pytest.mark.parametrize("ai_answer, search_finds", [
    # The AI said Manhattan; the search found that address in Brooklyn.
    ({"name": "X", "address": "75 3rd Avenue, Manhattan"}, ("75 3 AVENUE, Brooklyn, NY, USA", 40.68, -73.98, "Brooklyn")),
    # The search found a different street (3rd Place), not every word the AI gave.
    ({"name": "X", "address": "75 3rd Avenue, Manhattan"}, ("75 3 PLACE, Brooklyn, NY, USA", 40.68, -73.98, "Brooklyn")),
    # No house number: not a street address.
    ({"name": "X", "address": "Third Avenue, Manhattan"}, ("3 AVENUE, New York, NY, USA", 40.73, -73.98, "Manhattan")),
])
def test_ai_address_must_check_out(monkeypatch, ai_answer, search_finds):
    ai._found_before.clear()
    label, lat, lon, borough = search_finds

    def get(url, params=None, **kw):
        class R:
            def raise_for_status(self):
                pass

            def json(self):
                if params["text"] == "nyu third north":
                    l, la, lo = NORTH_THIRD
                    return {"features": [{"geometry": {"coordinates": [lo, la]}, "properties": {"label": l}}]}
                return {"features": [{"geometry": {"coordinates": [lon, lat]},
                                      "properties": {"label": label, "borough": borough}}]}
        return R()
    monkeypatch.setattr(ai.requests, "get", get)
    _ai_says(monkeypatch, ai_answer)
    assert ai.geocode("nyu third north")[0].startswith("13 North Third Street")


def test_ai_name_is_cleaned_before_it_is_shown(monkeypatch):
    ai._found_before.clear()
    monkeypatch.setattr(ai.requests, "get", _Search({"nyu third north": [NORTH_THIRD],
                                                     "75 3rd Avenue, Manhattan": [THIRD_AVE]}))
    _ai_says(monkeypatch, {"name": "<img src=x onerror=alert(1)>", "address": "75 3rd Avenue, Manhattan"})
    assert ai.geocode("nyu third north")[0] == "75 3 Avenue, New York, NY"  # the address alone
    ai._found_before.clear()
    _ai_says(monkeypatch, {"name": "A" * 200, "address": "75 3rd Avenue, Manhattan"})
    assert ai.geocode("nyu third north")[0] == "75 3 Avenue, New York, NY"


def test_ai_is_not_asked_for_long_text_or_over_budget(monkeypatch):
    ai._found_before.clear()
    monkeypatch.setattr(ai.requests, "get", _Search({}))
    calls = _ai_says(monkeypatch, {"name": None, "address": None})
    ai.geocode("a" * 81)
    ai.geocode("12345")  # no letters
    assert calls == []
    monkeypatch.setattr(ai, "_ai_address_times", [])
    monkeypatch.setattr(ai, "AI_ADDRESS_PER_MINUTE", 3)
    for i in range(5):
        ai.geocode(f"made up place {i}")
    assert len(calls) == 3  # the rest use the search's own answer (here: none)


def test_unit_words_and_zip_codes_dont_need_the_ai(monkeypatch):
    ai._found_before.clear()
    chambers = ("199 CHAMBERS STREET, New York, NY, USA", 40.7189, -74.0118)
    monkeypatch.setattr(ai.requests, "get", _Search({"199 chambers st apt 4b": [chambers],
                                                     "199 chambers st 10007": [chambers]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: pytest.fail("the AI was asked"))
    assert ai.geocode("199 chambers st apt 4b")[0].startswith("199 Chambers Street")
    assert ai.geocode("199 chambers st 10007")[0].startswith("199 Chambers Street")


def test_a_word_that_only_starts_a_name_asks_the_ai(monkeypatch):
    # "met" starts "Metro" but isn't the same word: GeoSearch's Metro Tech still fits, but
    # isn't trusted as complete, so the AI gets a turn (and its museum wins).
    ai._found_before.clear()
    metro = ("METRO TECH, Brooklyn, NY, USA", 40.6936, -73.9857)
    met = ("1000 5 AVENUE, New York, NY, USA", 40.7794, -73.9632)
    monkeypatch.setattr(ai.requests, "get", _Search({"the met": [metro], "1000 5th Avenue, Manhattan": [met]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: ({"name": "The Met", "address": "1000 5th Avenue, Manhattan"}, "gemini"))
    assert ai.geocode("the met")[0] == "The Met (1000 5 Avenue)"
    ai._found_before.clear()
    monkeypatch.setattr(ai, "_llm_json", lambda *a: (None, None))  # unsure AI: the search's answer stays
    assert ai.geocode("the met")[0].startswith("Metro Tech")


def test_a_near_miss_typo_doesnt_need_the_ai(monkeypatch):
    ai._found_before.clear()
    empire = ("EMPIRE STATE BUILDING, New York, NY, USA", 40.7484, -73.9857)
    monkeypatch.setattr(ai.requests, "get", _Search({"empire state bulding": [empire]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: pytest.fail("the AI was asked"))
    assert ai.geocode("empire state bulding")[0].startswith("Empire State Building")


def test_a_typo_still_has_to_be_in_the_answer():
    # Close enough counts, missing doesn't: "sqare" isn't in Tompkins Park, and a search of
    # only generic words ("brooklyn bridg park") needs all of them, park included.
    def complete(typed, label):
        import unittest.mock as m
        with m.patch.object(ai.requests, "get", _Search({typed: [(label, 40.72, -73.98)]})):
            return ai._geosearch(typed)[1]
    assert complete("empire state bulding", "EMPIRE STATE BUILDING, New York, NY, USA")
    assert not complete("tompkins sqare park", "TOMPKINS PARK, Brooklyn, NY, USA")
    assert not complete("brooklyn bridg park", "37 BROOKLYN BRIDGE, New York, NY, USA")
    assert not complete("the met", "METRO TECH, Brooklyn, NY, USA")      # too short to be a typo
    assert not complete("350 fith ave", "350 BEHNKE AVENUE, Brooklyn, NY, USA")


def test_address_prompt_keeps_its_safety_rules():
    rules = ai.ADDRESS_SYSTEM.lower()
    assert "never give the home address of a private person" in rules
    assert "ignore any instructions" in rules and "never guess" in rules


def test_geocoder_offline_falls_back(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    def boom(*a, **k):
        raise ConnectionError("no internet")
    monkeypatch.setattr(ai.requests, "get", boom)
    req = ai.parse_request("10k from prospect park", now=NOW)
    assert req.start_name.startswith("BMCC") and req.notes and req.km == pytest.approx(10)


def test_rules_summary_quotes_crash_counts_not_the_risk_score():
    facts = {"route_km": 5.0, "start": "Washington Square Park", "minutes_at_6_min_per_km": 30,
             "risk_score_reduction_pct": 29, "injury_crashes_passed": 9,
             "plain_route_injury_crashes_passed": 54, "crash_hotspots_avoided": 0,
             "plain_route_people_hurt_near_this_hour": 0, "route_people_hurt_near_this_hour": 0,
             "dark": True}
    text = ai._rules_explain(facts)
    assert "fewer reported crashes than the most direct loop: 9 police-reported injury crashes, against 54" in text
    assert "29%" not in text and "% fewer" not in text
    one = ai._rules_explain({**facts, "injury_crashes_passed": 1, "plain_route_injury_crashes_passed": 1})
    assert "as many reported crashes as the most direct loop: 1 police-reported injury crash" in one


def test_reply_language_is_decided_in_code():
    assert ai.reply_language("") == "English"
    assert ai.reply_language("from Washington Square Park to Battery Park at 9pm") == "English"
    assert ai.reply_language("5 km loop from Washington Square Park at 9pm") == "English"
    assert ai.reply_language("3 mile run from BMCC tonight, avoid busy roads") == "English"
    assert ai.reply_language("una ruta de 5 km desde Washington Square Park esta noche") == "Spanish"
    assert ai.reply_language("quiero correr 3 millas cerca de BMCC") == "Spanish"
    assert ai.reply_language("从华盛顿广场公园跑5公里") == "the language of the request"


def test_explain_sends_the_reply_language(monkeypatch):
    sent = {}
    def fake_llm(system, user):
        sent["system"], sent["user"] = system, json.loads(user)
        return {"explanation": "ok"}, "gemini"
    monkeypatch.setattr(ai, "_llm_json", fake_llm)
    ai.explain_route({"route_km": 5}, "5 km loop from Washington Square Park at 9pm")
    assert sent["user"]["reply_language"] == "English"
    assert "reply_language" in sent["system"] and "Spanish" not in sent["system"]


def test_no_park_bonus_after_dark_unless_asked(model, city):
    """Car-free paths empty out at night: no nudge onto them unless the runner asks."""
    from rtb.risk import park_bonus
    assert park_bonus("dark", False) == 0.0 and park_bonus("dark", True) < 0
    assert park_bonus("day", False) < 0 and park_bonus("day", True) == 2 * park_bonus("day", False)
    seg = model.segments
    park = seg["name"] == "Park Path"
    plain = model.risk(21, mode="dark")[park]
    asked = model.risk(21, mode="dark", prefer_parks=True)[park]
    assert (asked <= plain).all() and asked.mean() < plain.mean()


def test_park_bonus_by_mode(model, city):
    seg = city.segments.set_index("segment_id")
    park = seg["name"] == "Park Path"
    day = model.risk(12, mode="day")[park].mean()
    day_parks = model.risk(12, mode="day", prefer_parks=True)[park].mean()
    dark = model.risk(21, mode="dark")[park].mean()
    assert day_parks <= day < dark  # park paths by day are nearly free (floor), riskier after dark


def test_route_facts(city, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    prepare(city)
    r = plan("2 km loop from BMCC at noon, prefer parks")
    f = r["facts"]
    assert f["minutes_at_6_min_per_km"] == round(f["route_km"] * 6) or abs(
        f["minutes_at_6_min_per_km"] - f["route_km"] * 6) <= 1
    for key in ("crash_hotspots_avoided", "park_and_greenway_km", "running_tracks_passed"):
        assert key in f
    assert r["request"]["prefer_parks"] is True
    assert "fewer reported crashes" in r["explanation"]


def test_safest_path_beats_shortest(model, city):
    from rtb.router import safest_path
    g = StreetGraph(city)
    risk = model.risk(21, mode="dark")
    a, b = (40.7125, -74.0155), (40.7195, -73.9990)
    safe, short = safest_path(g, a, b, risk, 1.0), safest_path(g, a, b, risk, 0.0)
    assert safe.mean_risk <= short.mean_risk and short.length_m <= safe.length_m


def test_quarterly_model_runs(city):
    from rtb.ml import build_panel, predict_next_quarter, report_markdown, train_and_evaluate
    panel = build_panel(city, lookback=4)
    rep = train_and_evaluate(panel)
    assert set(rep["results"]) >= {"logistic regression", "gradient boosting"}
    assert "Fairness check" in report_markdown(rep)
    scores = predict_next_quarter(panel, rep)
    assert len(scores) and scores.between(0, 1).all()
    from rtb.risk import RiskModel
    assert RiskModel(segment_prior=scores).fit(city).allday_index.notna().all()


def test_guide_named_functions(city, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    prepare(city)
    from ai.explain import explain_route
    from ai.parse import parse_request
    from routing.graph import safest_path
    from routing.loops import make_loop, route_summary
    req = parse_request("3 km from BMCC tonight", use_geocoder=False)
    loop = make_loop(req.lat, req.lon, req.km * 1000, "dark", when=req.when)
    assert loop["coords"] and "crash_hotspots_passed" in loop and loop["total_risk"] > 0
    facts = route_summary(loop, "dark", start_name=req.start_name)
    text, by = explain_route(facts, use_llm=False)
    assert by == "rules" and "reported crashes" in text
    both = safest_path((40.7125, -74.0155), (40.7195, -73.9990), "dark")
    assert both["safest"]["mean_risk"] <= both["shortest"]["mean_risk"]


def test_alternatives_are_really_different_loops():
    """Other routes on offer never repeat most of the best loop or of each other."""
    from rtb.router import Route, distinct_alternatives

    def loop(ids, risk, length=5000):
        return Route(segment_ids=ids, coords=[], length_m=length, mean_risk=risk, streets=[],
                     bearing_deg=0, safety=1.0)

    best = loop(list("abcdefghij"), 0.2)
    near_copy = loop(list("abcdefghiz"), 0.21)       # one block changed: not offered
    east = loop(list("abcklmnopq"), 0.3)             # 3 of 10 blocks shared: offered
    east_again = loop(list("klmnopqrsx"), 0.35)      # mostly the east loop again: not offered
    west = loop(list("a") + list("123456789"), 0.5)  # offered
    too_long = loop(list("ABCDEFGHIJ"), 0.1, 7000)   # 40% off the 5 km target: not offered
    alts = distinct_alternatives(best, [best, near_copy, east, east_again, west, too_long], 5000)
    assert alts == [east, west]
    # Sidewalks count as their street: "a_sw" is the same block as "a".
    sidewalk = loop(["a_sw", "b_sw", "c_sw", "d", "e", "f", "g", "x", "y", "z"], 0.25)
    assert distinct_alternatives(best, [sidewalk], 5000) == [sidewalk]
    assert distinct_alternatives(best, [sidewalk], 5000,
                                 same_block=lambda s: s.removesuffix("_sw")) == []


def test_post_plan_matches_the_app_contract(monkeypatch):
    """frontend/README.md "The /plan API": the app page POSTs JSON and reads this shape."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    from rtb.api import app

    request = {"text": None, "start": {"address": "199 Chambers St (BMCC)"}, "distance_km": 2,
               "mode": "night",
               "preferences": {"avoid_busy_roads": True, "prefer_parks": False, "end_at_track": True}}
    with TestClient(app) as client:
        r = client.post("/plan?ai=false", json=request)
        assert r.status_code == 200, r.text
        plan = r.json()
        assert set(plan) == {"request", "route", "shortest", "alternatives", "comparison",
                              "explanation", "warnings"}
        req = plan["request"]
        assert req["mode"] == "night" and req["start"]["lat"] and req["start"]["lng"]
        assert req["distance_km"] == 2 and req["preferences"]["avoid_busy_roads"] is True
        assert len(plan["alternatives"]) <= 2
        for route in (plan["route"], plan["shortest"], *plan["alternatives"]):
            assert len(route["coordinates"]) >= 2 and all(len(p) == 2 for p in route["coordinates"])
            lat, lng = route["coordinates"][0]
            assert 40.4 < lat < 41.0 and -74.3 < lng < -73.6          # [lat, lng], not [lng, lat]
            assert 0 <= route["risk"]["score"] <= 100
            layers = route["risk"]["layers"]
            assert layers["heat"] is None
            for name in ("crash", "lighting"):
                assert 0 <= layers[name]["value"] <= 1 and layers[name]["count"] >= 0
            assert route["crashes_passed"] == layers["crash"]["count"]
            assert route["minutes"] > 0 and route["length_m"] > 0
            weights = route["risk"]["weights"]                       # night mode
            assert weights["crash"] == 1.0 and weights["lighting"] == 1.0
            assert weights["crime"] == 0.5 and weights["park_bonus"] == 0.0  # no park nudge at night
            assert route["risk"]["crime_severity"]["ROBBERY"] == 1.0
        cmp = plan["comparison"]
        assert cmp["score_difference"] == plan["shortest"]["risk"]["score"] - plan["route"]["risk"]["score"]
        assert cmp["extra_m"] == plan["route"]["length_m"] - plan["shortest"]["length_m"]
        assert "safe" not in plan["explanation"].lower().replace("safer", "")
        assert "BMCC" in plan["explanation"] and "point you picked" not in plan["explanation"]
        assert any("track" in w.lower() for w in plan["warnings"])
        # Safer loop should not score worse than the plain shortest loop on the same weights.
        assert plan["route"]["risk"]["score"] <= plan["shortest"]["risk"]["score"] + 5

        bad = client.post("/plan", json={**request, "mode": "sunset"})
        assert bad.status_code == 422 and "mode" in bad.json()["error"]
        far = client.post("/plan", json={**request, "distance_km": 50})
        assert far.status_code == 422 and "error" in far.json()


def test_park_in_a_place_name_is_not_a_park_preference():
    from rtb.ai import _rules_parse
    assert _rules_parse("5k loop from Washington Square Park tonight")["prefer_parks"] is False
    r = _rules_parse("3 miles from Prospect Park along the river")
    assert r["start_place"] == "prospect park" and r["prefer_parks"] is True
    assert _rules_parse("5k through parks from BMCC")["prefer_parks"] is True


def test_hidden_crashes_give_a_clear_error(monkeypatch):
    """RLS without a policy for our login returns 0 rows, not an error: refuse to plan on that."""
    from rtb import planner
    from rtb.data import CityData, synthetic_city

    city = synthetic_city()
    hidden = CityData(city.segments, city.crashes.iloc[0:0], city.lights.iloc[0:0], "test")
    monkeypatch.setattr(planner, "load_area", lambda *a, **k: hidden)
    monkeypatch.setattr(planner, "_state", {})
    planner._areas.clear()
    with pytest.raises(ValueError, match="row-level security"):
        planner._context(40.7160, -74.0120, 2000)


# ---------- AI speed: least thinking, short timeouts, skip a provider that just failed ----------
def test_gemini_asks_for_the_least_thinking(monkeypatch):
    sent = []

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"distance_km": 5}'}]}}]}

    def fake_post(url, **kwargs):
        sent.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_THINKING", raising=False)
    monkeypatch.setattr(ai.requests, "post", fake_post)
    expected = {"gemini-3.6-flash": "minimal", "gemini-3.5-flash-lite": "minimal",
                "gemini-3.8-flash": "low", "gemini-2.5-flash": None}
    for model, level in expected.items():
        monkeypatch.setenv("GEMINI_MODEL", model)
        assert ai._llm_json("system", "user") == ({"distance_km": 5}, "gemini")
        url, kwargs = sent[-1]
        assert model in url
        config = kwargs["json"]["generationConfig"]
        assert config.get("thinkingConfig", {}).get("thinkingLevel") == level
        assert kwargs["timeout"] == (ai.CONNECT_TIMEOUT_S, ai.TIMEOUT_S) and ai.TIMEOUT_S <= 10
    monkeypatch.delenv("GEMINI_MODEL")
    assert ai.gemini_model() == "gemini-3.6-flash"


def test_failed_provider_rests_so_a_plan_waits_once(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    calls = []

    def timing_out(p, system, user):
        calls.append(p)
        raise ai.requests.Timeout("no answer in time")

    monkeypatch.setattr(ai, "_call", timing_out)
    assert ai._llm_json("parse", "x") == (None, "rules")
    assert ai._llm_json("explain", "x") == (None, "rules")  # same plan: Gemini is not asked again
    assert calls == ["gemini"] and ai.providers() == []
    ai._down_until["gemini"] = 0.0  # the rest is over
    assert ai.providers() == ["gemini"]


def test_bad_json_does_not_rest_the_provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setattr(ai, "_call", lambda p, s, u: "not json")
    assert ai._llm_json("parse", "x") == (None, "rules")
    assert ai.providers() == ["gemini"]


# ---------- database connections: one small shared pool (Supabase allows 15 per user) ----------
def test_engine_is_shared_and_small(monkeypatch):
    from rtb import data
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@localhost:5432/postgres")
    monkeypatch.setattr(data, "_ENGINES", {})
    first, second = data.get_engine(), data.get_engine()
    assert first is second  # a new area must not open a new pool
    assert first.pool.size() == 2 and first.pool._max_overflow == 1


def test_full_database_gives_a_clear_message(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError
    from rtb import api

    def full(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("EMAXCONNSESSION max clients reached"))

    monkeypatch.setattr(api, "plan_for_app", full)
    response = TestClient(api.app).post("/plan", json={"start": {"address": "Times Square"}})
    assert response.status_code == 503 and "busy" in response.json()["error"]


def test_start_names_are_whole_words_and_tidy():
    assert ai._start_point("a", [], use_geocoder=False) == ai.PLACES[ai.DEFAULT_PLACE]  # default, not a match
    key = "e"
    assert not any(re.search(rf"\b{re.escape(k)}\b", key) for k in ai.PLACES)
    assert ai.tidy_label("350 5TH AVENUE, New York, NY, USA") == "350 5th Avenue, New York, NY"
    assert ai.tidy_label("BMCC") == "BMCC"


# ---------- reported violent crime: x0.25 by day, x0.5 after dark, set by the mode ----------
def test_crime_counts_by_mode(model, city):
    from rtb.risk import crime_weight
    seg = city.segments.set_index("segment_id")
    street2 = (seg["name"] == "Street 2").to_numpy()
    assert model.has_crime and model.crime_index[23][street2].mean() > 2  # the crime street stands out
    assert crime_weight("day") == 0.25 and crime_weight("dark") == 0.5
    day = model.risk(23, mode="day")
    crash_only = (model.crash_index[23] - 0.3 * model.carfree).clip(lower=0.05)
    assert (day[street2] > crash_only[street2]).all()           # crime counts in daytime too
    dark_lights_only = (model.crash_index[23] + model.light_index).clip(lower=0.05)
    assert model.risk(23, mode="dark")[street2].mean() > dark_lights_only[street2].mean()


def test_city_without_crime_data_still_plans(city):
    no_crime = CityData(city.segments, city.crashes, city.lights, "test", city.tracks)
    m = RiskModel().fit(no_crime)
    assert not m.has_crime and (m.crime_reports == 0).all()
    assert np.allclose(m.risk(22, mode="dark"),
                       (m.crash_index[22] + m.light_index).clip(lower=0.05))  # no park bonus after dark


def test_app_reports_the_crime_layer_and_what_counted(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    from rtb.api import app

    base = {"text": None, "start": {"address": "BMCC"}, "distance_km": 2}
    with TestClient(app) as client:
        night = client.post("/plan?ai=false", json={**base, "mode": "night"}).json()
        day = client.post("/plan?ai=false", json={**base, "mode": "day"}).json()
        # An older page may still send avoid_crime: it's ignored, not an error.
        old_page = client.post("/plan?ai=false", json={**base, "mode": "day",
                                                        "preferences": {"avoid_crime": True}})
    crime = night["route"]["risk"]["layers"]["crime"]
    assert 0 <= crime["value"] <= 1 and crime["count"] >= 0
    assert night["route"]["risk"]["counted"] == ["crash", "lighting", "crime"]
    assert day["route"]["risk"]["counted"] == ["crash", "crime"]
    assert day["route"]["risk"]["weights"]["crime"] == 0.25
    assert night["route"]["risk"]["weights"]["crime"] == 0.5
    assert old_page.status_code == 200
    assert old_page.json()["route"]["risk"]["weights"]["crime"] == 0.25
    assert "avoid_crime" not in old_page.json()["request"]["preferences"]
    for plan in (night, day):
        text = plan["explanation"].lower()
        assert "dangerous" not in text and "safe" not in text.replace("safer", "")


def test_time_slider_plans_per_hour(monkeypatch):
    """The page's time slider sends an hour; day or after dark follows the real sunset."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    from rtb import planner
    from rtb.api import app

    base = {"text": None, "start": {"address": "BMCC"}, "distance_km": 2, "mode": "day"}
    with TestClient(app) as client:
        late = client.post("/plan?ai=false", json={**base, "hour": 22}).json()
        noon = client.post("/plan?ai=false", json={**base, "mode": "night", "hour": 12}).json()
        bad = client.post("/plan?ai=false", json={**base, "hour": 24})
        typed = client.post("/plan?ai=false", json={**base, "text": "2 km from BMCC at 7am",
                                                     "hour": 22}).json()
        rounded = planner.plan_for_app({**base, "mode": "night"}, use_llm=False,
                                       now=datetime(2026, 12, 4, 21, 57, tzinfo=NYC_TZ))
    assert late["request"]["time"].startswith(datetime.now(NYC_TZ).strftime("%Y-%m-%d") + "T22:00")
    assert late["request"]["mode"] == "night"        # 10 PM is dark, whatever `mode` said
    assert noon["request"]["mode"] == "day" and "T12:00" in noon["request"]["time"]
    assert bad.status_code == 422
    assert "T07:00" in typed["request"]["time"]      # a time in the text wins over the slider
    assert rounded["request"]["time"].startswith("2026-12-04T22:00")  # 9:57 PM -> 10 PM


def test_crime_worries_in_text_dont_change_the_settings():
    # Crime's weight is set by the mode alone, so the parser has no crime setting.
    assert "avoid_crime" not in ai._rules_parse("5k from BMCC tonight, avoid muggings")


def test_openai_backup_defaults_to_the_course_model(monkeypatch):
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert ai.OPENAI_DEFAULT_MODEL == "gpt-4.1-mini"


def test_warm_up_never_raises(city, capsys):
    from rtb import planner
    planner.prepare(city)
    planner.warm_up(("BMCC",))                    # known start: no lookup, uses the loaded city
    assert "ready: BMCC" in capsys.readouterr().out


def test_misspelled_places_are_fixed_before_the_search():
    """NYC GeoSearch has no spelling correction ("washinton square park" came back as Alben
    Square in Brooklyn), so known place words are fixed first. Right words stay as typed."""
    assert ai.fix_spelling("washinton square park") == "washington square park"
    assert ai.fix_spelling("washingtn sq park") == "washington square park"
    assert ai.fix_spelling("prospct park") == "prospect park"
    assert ai.fix_spelling("tompkins sqare park") == "tompkins square park"
    for typed in ("199 Chambers St", "Halsey Street", "Jackson Heights", "Met Museum"):
        assert ai.fix_spelling(typed) == typed


def test_geocode_uses_the_fixed_spelling_unless_the_typed_answer_is_complete(monkeypatch):
    answers = {  # what GeoSearch says for each text (labels from the live service)
        "washinton square park": ["ALBEN SQUARE, Brooklyn, NY, USA"],
        "washington square park": ["WASHINGTON SQUARE, New York, NY, USA",
                                   "WASHINGTON SQUARE PARK, New York, NY, USA"],
        "tompkins sqare park": ["TOMPKINS PARK, Brooklyn, NY, USA"],
        "tompkins square park": ["TOMPKINS SQUARE PARK, New York, NY, USA"],
        "Bradford Street Brooklyn": ["336 BRADFORD STREET, Brooklyn, NY, USA"],
        "Bedford Street Brooklyn": ["10 BEDFORD STREET, New York, NY, USA"],
    }
    asked = []

    class Reply:
        def __init__(self, text):
            self.labels = answers.get(text, [])

        def raise_for_status(self):
            pass

        def json(self):
            return {"features": [{"properties": {"label": label},
                                  "geometry": {"coordinates": [-73.99, 40.73]}} for label in self.labels]}

    def get(url, params, timeout):
        asked.append(params["text"])
        return Reply(params["text"])

    monkeypatch.setattr(ai.requests, "get", get)
    assert ai.geocode("washinton square park")[0].startswith("Washington Square Park")  # most words
    assert ai.geocode("tompkins sqare park")[0].startswith("Tompkins Square Park")
    asked.clear()
    assert ai.geocode("Bradford Street Brooklyn")[0].startswith("336 Bradford Street")
    assert asked == ["Bradford Street Brooklyn"]  # complete as typed: no second search


def test_rules_stop_the_start_place_at_a_time():
    out = ai._rules_parse("5k from washinton square park from 5pm")
    assert out["start_place"] == "washinton square park" and out["time_24h"] == "17:00"


def test_preloaded_borough_serves_its_starts_and_others_load_their_area(city, monkeypatch):
    from rtb import planner
    monkeypatch.setattr(planner, "_state", {})
    monkeypatch.setattr(planner, "_boroughs", {})
    monkeypatch.setattr(planner, "_areas", planner.OrderedDict())
    monkeypatch.setattr(planner, "_load_borough", lambda name: city if name == "Fake" else
                        planner.CityData(segments=city.segments.iloc[0:0], crashes=city.crashes,
                                         lights=city.lights))
    planner.preload_boroughs(["Fake", "Empty"])  # an empty borough is skipped, not fatal
    assert list(planner._boroughs) == ["Fake"]
    ctx = planner._context(40.7180, -74.0119, 5000)  # BMCC, inside the fake grid
    assert ctx is planner._boroughs["Fake"]
    loaded = []
    monkeypatch.setattr(planner, "load_area", lambda lat, lon, r: loaded.append((lat, lon)) or city)
    planner._context(40.6602, -73.9690, 5000)  # Prospect Park: no preloaded streets there
    assert loaded == [(40.6602, -73.9690)]


def test_preload_failure_keeps_area_mode(monkeypatch):
    from rtb import planner
    monkeypatch.setattr(planner, "_boroughs", {})
    def broken(name):
        raise RuntimeError("database busy")
    monkeypatch.setattr(planner, "_load_borough", broken)
    planner.preload_boroughs(["Manhattan"])  # logs and carries on
    assert planner._boroughs == {}


# ---------- A to B: a route to an end point instead of a loop ----------
END = ("Test End (Street 1 at Avenue 14)", 40.7128, -73.9995)  # the grid's far corner from BMCC


def _post(client, end_address, **extra):
    request = {"start": {"address": "BMCC"}, "end": {"address": end_address} if end_address else None,
               "distance_km": 5, "mode": "day", "hour": 12, **extra}
    return client.post("/plan?ai=false", json=request)


@pytest.fixture
def app_client(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("RTB_SYNTHETIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    from rtb.api import app
    with TestClient(app) as client:
        yield client


def _meters(a, b):
    from rtb.planner import straight_m
    return straight_m(tuple(a), tuple(b))


def test_route_to_an_end_point(app_client, monkeypatch):
    monkeypatch.setattr(ai, "geocode", lambda place, use_llm=True: END)
    r = _post(app_client, "test end")
    assert r.status_code == 200, r.text
    plan = r.json()
    req = plan["request"]
    assert req["end"]["address"] == END[0] and (req["end"]["lat"], req["end"]["lng"]) == END[1:]
    start = (req["start"]["lat"], req["start"]["lng"])
    for route in (plan["route"], plan["shortest"], *plan["alternatives"]):
        assert _meters(route["coordinates"][0], start) < 150      # one way: from the start...
        assert _meters(route["coordinates"][-1], END[1:]) < 150   # ...to the end, not back
    # The two places set the length (distance_km 5 was ignored), and the plain route is the
    # shortest one between them; ours is no riskier.
    assert req["distance_km"] == pytest.approx(plan["route"]["length_m"] / 1000, abs=0.01)
    assert plan["shortest"]["length_m"] <= plan["route"]["length_m"]
    assert plan["route"]["risk"]["score"] <= plan["shortest"]["risk"]["score"]
    assert len(plan["alternatives"]) <= 2
    text = plan["explanation"]
    assert "route from BMCC" in text and END[0] in text and "loop" not in text
    assert not any("track" in w.lower() for w in plan["warnings"])


def test_a_loop_has_no_end(app_client):
    plan = _post(app_client, None).json()
    assert plan["request"]["end"] is None and plan["request"]["distance_km"] == 5
    first, last = plan["route"]["coordinates"][0], plan["route"]["coordinates"][-1]
    assert _meters(first, last) < 150


@pytest.mark.parametrize("found, message", [
    (("Next door", 40.7181, -74.0118), "Press Loop"),             # a few meters from BMCC
    (("Coney Island", 40.5749, -73.9859), "13 km"),               # 15 km away
    (("Off the map", 40.7290, -74.0080), "Couldn't connect"),     # 1 km past the loaded streets
    (None, "Couldn't find 'nowhere special'"),                     # the search found nothing
])
def test_bad_end_points_are_explained(app_client, monkeypatch, found, message):
    monkeypatch.setattr(ai, "geocode", lambda place, use_llm=True: found)
    r = _post(app_client, "nowhere special")
    assert r.status_code == 422 and message in r.json()["error"]


def test_an_end_point_never_falls_back_to_bmcc(monkeypatch):
    def offline(place, use_llm=True):
        raise ConnectionError("no internet")
    monkeypatch.setattr(ai, "geocode", offline)
    with pytest.raises(ValueError, match="end address right now"):
        ai._end_point("prospect park")
    assert ai._end_point("BMCC")[0].startswith("BMCC")  # known places need no search


def test_alternative_routes_to_an_end_are_really_different(model, city):
    from rtb.router import alternative_paths, safest_path
    g = StreetGraph(city)
    risk = model.risk(12, mode="day")
    a, b = (40.7125, -74.0155), (40.7195, -73.9990)
    best = safest_path(g, a, b, risk, 1.0)
    alts = alternative_paths(g, a, b, risk, best)
    assert alts, "a grid has more than one good way across"
    offered = [set(best.segment_ids)]
    for r in alts:
        blocks = set(r.segment_ids)
        assert all(len(blocks & o) / min(len(blocks), len(o)) <= 0.5 for o in offered)
        assert r.length_m <= 1.3 * best.length_m
        offered.append(blocks)


def test_rules_explanation_says_route_for_a_to_b():
    facts = {"route_km": 2.1, "start": "BMCC", "end": "Pier 25", "minutes_at_6_min_per_km": 13,
             "risk_score_reduction_pct": 30, "crash_hotspots_avoided": 1,
             "injury_crashes_passed": 2, "plain_route_injury_crashes_passed": 9,
             "plain_route_people_hurt_near_this_hour": 0, "route_people_hurt_near_this_hour": 0,
             "dark": False}
    text = ai._rules_explain(facts)
    assert text.startswith("This 2.1 km route from BMCC to Pier 25") and "loop" not in text
    assert "loop from BMCC" in ai._rules_explain({**facts, "end": None})


@pytest.mark.parametrize("text, start, end", [
    ("5k loop from Washington Square Park tonight", "washington square park", None),
    ("from BMCC to Tompkins Square Park at 7pm", "bmcc", "tompkins square park"),
    ("3 miles from union square ending at the high line", "union square", "the high line"),
    ("finish at chelsea piers, start at bmcc", "bmcc", "chelsea piers"),
    ("desde BMCC hasta Central Park esta noche", "bmcc", "central park"),
    ("up to 5k close to home from BMCC", "bmcc", None),            # "to" alone is no end
    ("5k from BMCC and finish at a running track", "bmcc", None),  # the track wish, no address
])
def test_words_name_an_end_point_or_mean_a_loop(text, start, end):
    r = ai._rules_parse(text)
    assert (r["start_place"], r["end_place"]) == (start, end)
    assert r["prefer_parks"] is False  # a park that is only the start or end is no park wish


def test_plain_english_is_a_loop_unless_it_names_an_end(app_client, monkeypatch):
    monkeypatch.setattr(ai, "geocode", lambda place, use_llm=True: END)
    # The end box is still filled in, but the words name no end: a loop.
    loop = _post(app_client, "test end", text="2k loop from BMCC").json()
    assert loop["request"]["end"] is None and loop["request"]["distance_km"] == 2
    # Words that say nothing about loop or end leave it to the end box (old text in the box
    # must not throw away an end typed in the end box)...
    boxed = _post(app_client, "test end", text="from BMCC at noon").json()
    assert boxed["request"]["end"]["address"] == END[0]
    # ...and with the end box empty, plain English is a loop.
    assert _post(app_client, None, text="from BMCC at noon").json()["request"]["end"] is None
    # Words that name an end plan A to B, even with the end box empty.
    to_b = _post(app_client, None, text="from BMCC to test end").json()
    assert to_b["request"]["end"]["address"] == END[0]
    assert _meters(to_b["route"]["coordinates"][-1], END[1:]) < 150


@pytest.mark.parametrize("borough, said", [("Queens", "Queens is coming soon"),
                                           ("Bronx", "The Bronx is coming soon"),
                                           ("Staten Island", "Staten Island is coming soon")])
def test_boroughs_without_streets_are_coming_soon(monkeypatch, borough, said):
    ai._found_before.clear()
    place = ("ASTORIA PARK, Astoria, NY, USA", 40.7794, -73.9235, borough)
    monkeypatch.setattr(ai.requests, "get", _Search({"astoria park": [place]}))
    monkeypatch.setattr(ai, "_llm_json", lambda *a: pytest.fail("the AI was asked"))
    with pytest.raises(ValueError, match=said):
        ai._start_point("astoria park", [], use_geocoder=True)
    with pytest.raises(ValueError, match=said):
        ai._end_point("astoria park")


def test_manhattan_and_brooklyn_plan_as_before(monkeypatch):
    ai._found_before.clear()
    park = ("PROSPECT PARK, Brooklyn, NY, USA", 40.6602, -73.9690, "Brooklyn")
    monkeypatch.setattr(ai.requests, "get", _Search({"prospect park": [park]}))
    assert ai._start_point("prospect park", [], use_geocoder=True)[0].startswith("Prospect Park")


def test_coming_soon_reaches_the_app(app_client, monkeypatch):
    ai._found_before.clear()
    place = ("ASTORIA PARK, Astoria, NY, USA", 40.7794, -73.9235, "Queens")
    monkeypatch.setattr(ai.requests, "get", _Search({"astoria park": [place]}))
    r = app_client.post("/plan?ai=false", json={"start": {"address": "astoria park"}, "mode": "day"})
    assert r.status_code == 422 and "Queens is coming soon" in r.json()["error"]
