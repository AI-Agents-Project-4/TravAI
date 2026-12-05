"""Opt-in live flights and hotels (TRAVAI_LIVE_FLIGHTS_HOTELS=1).

Off by default. When on, Ignav and SerpApi (and only they, besides Geoapify) may be called for flight and hotel searches,
capped per trip; anything that fails, hits the cap, lacks a key or finds nothing falls back to the closest recording and
the price says so. TRAVAI_ALLOW_NETWORK stays unset throughout. No test here reaches the network: the guarded fetch is faked."""

import json
import os
import socket
import subprocess
from urllib.parse import urlsplit

import pytest

from research import agent, core, sandbox, sources
from research.security import budget as B
from research.security import config
from research.security.fetch_guard import FetchResult
from research.security.network_policy import (ENV_VAR, LIVE_PROVIDERS_ENV_VAR, claude_allowed, host_is_live,
                                              live_providers_enabled, network_allowed)

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(os.path.dirname(HERE), "fixtures")
IGNAV = json.load(open(os.path.join(FIX, "ignav_den_hnd_roundtrip.json")))
SERP = json.load(open(os.path.join(FIX, "serp_tokyo_hotels.json")))
KEYS = {"IGNAV_API_KEY": "ignav-key-123", "SERP_API_KEY": "serp-key-456"}


@pytest.fixture(autouse=True)
def base(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.delenv(LIVE_PROVIDERS_ENV_VAR, raising=False)
    monkeypatch.delenv("TRAVAI_SANDBOX_DATA", raising=False)
    monkeypatch.setattr(core, "ENV", dict(KEYS))
    monkeypatch.setattr(core, "LIVE_HTTP_CACHE", str(tmp_path / "live_cache"))
    monkeypatch.setattr(core, "HTTP_CACHE", str(tmp_path / "http_cache"))     # nothing cached unless a test puts it there
    monkeypatch.setattr(sandbox, "MISSES", str(tmp_path / "misses.jsonl"))
    monkeypatch.setattr(core, "set_cache_ttl", core.set_cache_ttl)
    core.set_cache_ttl(None)

    def no_socket(*a, **k):
        raise AssertionError("a test opened a network connection")

    monkeypatch.setattr(socket, "create_connection", no_socket)
    monkeypatch.setattr(socket, "getaddrinfo", no_socket)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv(LIVE_PROVIDERS_ENV_VAR, "1")


class Net:
    """A fake guarded_fetch that records every request and answers per host."""

    def __init__(self, monkeypatch, handler=None):
        self.calls = []
        self.handler = handler or self.ok
        monkeypatch.setattr(core, "guarded_fetch", self)

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        return self.handler(url, kw)

    @staticmethod
    def ok(url, kw):
        if "/fares/booking-links" in url:
            return FetchResult(url, 200, b'{"booking_options": []}')
        if "/fares/" in url:
            return FetchResult(url, 200, json.dumps(IGNAV).encode())
        if "serpapi.com" in url:
            return FetchResult(url, 200, json.dumps(SERP).encode())
        raise AssertionError(f"unexpected host in a test: {url}")

    def hosts(self):
        return {urlsplit(u).hostname for u, _ in self.calls}


def trip_budget(**kw):
    return B.TripBudget(B.Limits(**kw))


def search(**kw):
    args = dict(origin="DEN", dest="HND", depart="2027-03-10", ret="2027-03-15", adults=1, offline=False)
    args.update(kw)
    return sources.ignav_roundtrip(args["origin"], args["dest"], args["depart"], args["ret"], args["adults"], args["offline"])


def hotels(**kw):
    args = dict(query="Tokyo hotels", check_in="2027-03-10", check_out="2027-03-15", adults=1, currency="USD", offline=False)
    args.update(kw)
    return sources.serp_hotels(args["query"], args["check_in"], args["check_out"], args["adults"], args["currency"], args["offline"])


# ---- the switch ----------------------------------------------------------


def test_off_by_default_and_only_exactly_1_turns_it_on(monkeypatch):
    assert not live_providers_enabled()
    for v in ("", "0", "true", "yes", " 1", "1 "):
        monkeypatch.setenv(LIVE_PROVIDERS_ENV_VAR, v)
        assert not live_providers_enabled()
    monkeypatch.setenv(LIVE_PROVIDERS_ENV_VAR, "1")
    assert live_providers_enabled()


def test_the_switch_does_not_turn_on_full_network_access(live):
    assert not network_allowed()                      # the backend's guard against TRAVAI_ALLOW_NETWORK still means something
    assert host_is_live("ignav.com") and host_is_live("serpapi.com")
    for host in ("api.frankfurter.dev", "travel.state.gov", "en.wikivoyage.org", "example.com", "evil-ignav.com"):
        assert not host_is_live(host), host
    assert host_is_live("api.geoapify.com")
    assert not claude_allowed(web=True)               # web search stays off
    assert claude_allowed(web=False)


def test_without_the_switch_the_providers_are_not_live():
    assert not host_is_live("ignav.com") and not host_is_live("serpapi.com")


# ---- flights -------------------------------------------------------------


def test_switch_off_never_calls_the_provider_even_with_keys(with_recordings, monkeypatch):
    net = Net(monkeypatch)
    with B.use(trip_budget()):
        r = search()
    assert net.calls == [] and r["_sandbox"]["recorded"]           # a recording, as before


def test_live_flights_are_used_and_labelled_live(live, monkeypatch):
    net = Net(monkeypatch)
    budget = trip_budget()
    with B.use(budget):
        r = search()
    assert r["itineraries"] and "_sandbox" not in r and all("_sandbox" not in it for it in r["itineraries"])
    assert net.hosts() == {"ignav.com"} and budget.provider_calls == 1 and budget.http_calls == 1
    sent = net.calls[0][1]["headers"]
    assert sent["X-Api-Key"] == KEYS["IGNAV_API_KEY"]               # the key goes in a header, never in a URL
    assert KEYS["IGNAV_API_KEY"] not in net.calls[0][0]


def test_live_response_goes_to_the_gitignored_cache_not_the_committed_fixtures(live, monkeypatch, tmp_path):
    Net(monkeypatch)
    with B.use(trip_budget()):
        search()
    assert os.listdir(tmp_path / "live_cache") and not os.path.exists(tmp_path / "http_cache")
    assert not any(KEYS["IGNAV_API_KEY"] in open(tmp_path / "live_cache" / f).read() for f in os.listdir(tmp_path / "live_cache"))


def test_a_repeat_search_is_served_from_the_cache_and_costs_no_call(live, monkeypatch):
    net = Net(monkeypatch)
    budget = trip_budget()
    with B.use(budget):
        search()
        search()
    assert len(net.calls) == 1 and budget.provider_calls == 1


def test_provider_failure_falls_back_to_a_recording_and_says_so(live, with_recordings, monkeypatch):
    Net(monkeypatch, lambda url, kw: FetchResult(url, 401, b'{"error": "bad key"}'))
    with B.use(trip_budget()):
        r = search()
    notes = [it["_sandbox"]["note"] for it in r["itineraries"]]
    assert notes and all("live Ignav lookup failed (HTTP 401)".lower() in n.lower() and "showing a recording" in n for n in notes)


def test_the_per_trip_cap_falls_back_instead_of_stopping_the_run(live, with_recordings, monkeypatch):
    net = Net(monkeypatch)
    budget = trip_budget(max_provider_calls=1)
    with B.use(budget):
        first = search()
        second = search(depart="2027-03-11", ret="2027-03-16")      # a different request: needs a real call, over the cap
    assert "_sandbox" not in first and len(net.calls) == 1 and budget.provider_calls == 1
    assert "call limit for this trip" in second["itineraries"][0]["_sandbox"]["note"]
    assert budget.stopped_by is None                                 # the cap is not a fatal limit


def test_live_lookups_need_an_active_trip_budget(live, with_recordings, monkeypatch):
    net = Net(monkeypatch)
    r = search()                                                     # no B.use(...)
    assert net.calls == [] and "_sandbox" in r["itineraries"][0]


def test_a_missing_key_skips_the_live_call(live, with_recordings, monkeypatch):
    monkeypatch.setattr(core, "ENV", {})
    net = Net(monkeypatch)
    with B.use(trip_budget()):
        r = search()
    assert net.calls == [] and "IGNAV_API_KEY is not set" in r["itineraries"][0]["_sandbox"]["note"]


def test_offline_never_goes_live(live, with_recordings, monkeypatch):
    net = Net(monkeypatch)
    with B.use(trip_budget()):
        r = search(offline=True)
    assert net.calls == [] and "_sandbox" in r["itineraries"][0]


def test_synthetic_test_data_never_goes_live(live, monkeypatch):
    monkeypatch.setenv("TRAVAI_SANDBOX_DATA", "synthetic")
    monkeypatch.setattr(sandbox, "_default", None)
    net = Net(monkeypatch)
    with B.use(trip_budget()):
        search()
    sandbox._default = None
    assert net.calls == []


def test_live_search_with_no_fares_falls_back_to_a_recording(live, with_recordings, monkeypatch):
    Net(monkeypatch, lambda url, kw: FetchResult(url, 200, b'{"itineraries": []}'))
    with B.use(trip_budget()):
        r = search()
    assert "returned no fares" in r["itineraries"][0]["_sandbox"]["note"]


def test_no_recording_and_no_live_data_is_a_gap_with_the_reason(live, with_recordings, monkeypatch):
    Net(monkeypatch, lambda url, kw: FetchResult(url, 500, b"{}"))
    monkeypatch.setattr(core.time, "sleep", lambda s: None)          # the client retries a 500; do not wait
    with B.use(trip_budget()):
        with pytest.raises(core.ApiError, match="no recorded fares.*live Ignav lookup failed"):
            search(origin="DEN", dest="MCO", depart="2027-02-03", ret="2027-02-08")


def test_booking_links_for_a_live_fare_are_a_live_call_too(live, monkeypatch):
    net = Net(monkeypatch)
    budget = trip_budget()
    with B.use(budget):
        out = sources.ignav_booking("not-in-any-recording", False)
    assert out == {"booking_options": []} and budget.provider_calls == 1 and "booking-links" in net.calls[0][0]


# ---- hotels --------------------------------------------------------------


def test_live_hotels_are_used_and_the_key_is_not_cached(live, monkeypatch, tmp_path):
    net = Net(monkeypatch)
    budget = trip_budget()
    with B.use(budget):
        r = hotels()
    assert r["properties"] and "_sandbox" not in r and net.hosts() == {"serpapi.com"} and budget.provider_calls == 1
    for f in os.listdir(tmp_path / "live_cache"):
        assert KEYS["SERP_API_KEY"] not in open(tmp_path / "live_cache" / f).read()


def test_live_hotels_with_nothing_priced_fall_back(live, with_recordings, monkeypatch):
    Net(monkeypatch, lambda url, kw: FetchResult(url, 200, b'{"properties": []}'))
    with B.use(trip_budget()):
        r = hotels()
    assert "returned no priced hotels" in r["_sandbox"]["note"]


# ---- a whole run ---------------------------------------------------------


def test_a_whole_run_mixes_live_flights_and_hotels_with_cached_everything_else(live, monkeypatch, tmp_path):
    """Only Ignav, SerpApi and Geoapify are reached; model calls are tools-off; prices are live and say so."""
    stop = {"query": "Tokyo, Japan", "city": "Tokyo", "country": "Japan", "country_code": "jp", "airports": ["HND"],
            "local_currency": "JPY", "advisory_country": "Japan", "cost_tier": 3, "daily_cost_usd": 100, "wikivoyage_title": "Tokyo"}
    cmds = []

    def fake_claude(cmd, **kw):
        cmds.append(cmd)
        out = {"origin_airport": "DEN", "notes": [], "stops": [stop], "trips": [], "items": [], "results": []}
        return type("P", (), {"stdout": json.dumps({"structured_output": out, "total_cost_usd": 0.01,
                                                    "usage": {"input_tokens": 5, "output_tokens": 5}}), "stderr": "", "returncode": 0})()

    monkeypatch.setattr(subprocess, "run", fake_claude)
    monkeypatch.setattr(core, "LLM_CACHE", str(tmp_path / "llm"))
    monkeypatch.setattr(core, "ENV", {**KEYS, "GEOAPIFY_API_KEY": "geo-key-789"})
    place = b'{"features": [{"properties": {"lat": 35.68, "lon": 139.76, "formatted": "Tokyo, Japan"}}]}'

    def handler(url, kw):
        host = urlsplit(url).hostname
        if host == "api.geoapify.com":
            return FetchResult(url, 200, b'{"features": []}' if "/v1/routing" in url else place)
        return Net.ok(url, kw)

    net = Net(monkeypatch, handler)
    req = {"origin": "DEN", "destinations": ["Tokyo, Japan"], "start_date": "2027-03-10", "duration_days": 5,
           "travelers": 1, "budget": 5000, "currency": "USD", "transport_modes": ["flight"], "request_id": "live-test"}
    out = agent.run(req)

    assert out["_schema_errors"] == []
    assert net.hosts() <= {"ignav.com", "serpapi.com", "api.geoapify.com"}
    assert net.hosts() >= {"ignav.com", "serpapi.com"}
    assert all(c[c.index("--tools") + 1] == "" for c in cmds)                           # no web search
    assert out["flights"] and out["lodging"]
    assert all("snapshot" not in (f["confidence"].get("notes") or "").lower() for f in out["flights"])
    assert all(f["price"]["price_type"] == "live_quote" for f in out["flights"])
    provider_calls = sum(1 for u, _ in net.calls if urlsplit(u).hostname in ("ignav.com", "serpapi.com"))
    assert out["_usage"]["live_provider_calls"] == provider_calls and 2 <= provider_calls <= config.MAX_LIVE_PROVIDER_CALLS_PER_TRIP
    assert any("Live lookups:" in n for n in out["notes"])
    assert "recorded snapshots, not live" not in out["feasibility"]["reasoning"]
    assert "live quotes" in out["feasibility"]["reasoning"]


def test_a_whole_run_without_the_switch_makes_no_provider_call(with_recordings, monkeypatch, tmp_path):
    net = Net(monkeypatch, lambda url, kw: (_ for _ in ()).throw(AssertionError(f"unexpected request {url}")))
    monkeypatch.setattr(core, "HTTP_CACHE", os.path.join(os.path.dirname(HERE), "fixtures", "http_cache"))   # the committed replay cache
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model call expected")))
    req = {"origin": "DEN", "destinations": ["Tokyo, Japan"], "start_date": "2027-03-10", "duration_days": 5,
           "travelers": 1, "budget": 5000, "currency": "USD", "transport_modes": ["flight"]}
    out = agent.run(req, offline=True)
    assert net.calls == [] and out["status"] == "ok" and out["_usage"].get("live_provider_calls") == 0
    assert not any("Live lookups" in n for n in out["notes"])
