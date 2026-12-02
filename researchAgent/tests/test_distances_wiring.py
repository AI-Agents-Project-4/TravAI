"""The distance matrix against the real plumbing: the HTTP cache, the key handling, the per-trip budget and run().
Only the last step of a request (`core.guarded_fetch`) is faked, so no network is used."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from research import agent, core, distances as D, sandbox, sources
from research.security import budget as B
from research.security.config import FETCH_ALLOWED_HOSTS
from research.security.fetch_guard import FetchResult

A, B_, C = (48.8566, 2.3522), (48.8606, 2.3376), (48.8530, 2.3499)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("TRAVAI_ALLOW_NETWORK", "1")          # these tests simulate a run that may reach Geoapify
    monkeypatch.setattr(core, "HTTP_CACHE", str(tmp_path / "http"))
    monkeypatch.setattr(core, "_TTL", None)
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    monkeypatch.setattr(core, "ENV", {"GEOAPIFY_API_KEY": "key-one-123456"})
    return tmp_path


def _fake_geoapify(monkeypatch, n):
    """A guarded_fetch that answers a matrix request for n x n points and records every call."""
    calls = []
    def fake(url, **kw):
        calls.append({"url": url, **kw})
        body = {"sources_to_targets": [[{"distance": 100.0 * (abs(i - j) + 1), "time": 60.0 * (abs(i - j) + 1)} for j in range(n)]
                                       for i in range(n)]}
        return FetchResult(url, 200, json.dumps(body).encode())
    monkeypatch.setattr(core, "guarded_fetch", fake)
    return calls


def test_geoapify_is_an_allowed_host_for_the_post():
    assert "api.geoapify.com" in FETCH_ALLOWED_HOSTS


def test_matrix_request_goes_through_the_guard_as_a_post_with_a_json_body(cache, monkeypatch):
    calls = _fake_geoapify(monkeypatch, 3)
    m = D.distance_matrix([A, B_, C], "walk")
    assert m["method"] == "road" and len(calls) == 1
    c = calls[0]
    assert c["method"] == "POST" and c["url"].startswith("https://api.geoapify.com/v1/routematrix?")
    sent = json.loads(c["body"])
    assert sent["mode"] == "walk" and len(sent["sources"]) == 3 == len(sent["targets"])
    assert m["km"][0][1] == 0.2 and m["minutes"][0][2] == 3          # 200 m and 180 s, from the fake answer


def test_second_identical_request_is_served_from_the_cache_and_the_key_is_not_part_of_it(cache, monkeypatch):
    calls = _fake_geoapify(monkeypatch, 3)
    first = D.distance_matrix([A, B_, C], "walk")
    monkeypatch.setattr(core, "ENV", {"GEOAPIFY_API_KEY": "a-different-key-999"})     # a rotated key must still hit the cache
    second = D.distance_matrix([A, B_, C], "walk")
    assert len(calls) == 1 and first["km"] == second["km"] and first["credits_used"] == 9 and second["credits_used"] == 0
    stored = "".join(open(os.path.join(core.HTTP_CACHE, f), encoding="utf-8").read() for f in os.listdir(core.HTTP_CACHE))
    assert "key-one-123456" not in stored and "a-different-key-999" not in stored   # keys never reach the cache files


def test_a_different_mode_is_a_different_request(cache, monkeypatch):
    calls = _fake_geoapify(monkeypatch, 3)
    D.distance_matrix([A, B_, C], "walk")
    D.distance_matrix([A, B_, C], "drive")
    assert len(calls) == 2


def test_offline_with_nothing_cached_returns_the_estimate_not_an_error(cache, monkeypatch):
    calls = _fake_geoapify(monkeypatch, 3)
    m = D.distance_matrix([A, B_, C], "walk", offline=True)
    assert m["method"] == "estimate" and "CacheMiss" in m["note"] and calls == []


def test_offline_replays_a_matrix_that_was_cached_earlier(cache, monkeypatch):
    _fake_geoapify(monkeypatch, 3)
    live = D.distance_matrix([A, B_, C], "walk")
    monkeypatch.setattr(core, "guarded_fetch", lambda *a, **k: pytest.fail("offline must not fetch"))
    replay = D.distance_matrix([A, B_, C], "walk", offline=True)
    assert replay["method"] == "road" and replay["km"] == live["km"] and replay["credits_used"] == 0   # a replay is free


def test_without_a_key_it_falls_back_instead_of_crashing(cache, monkeypatch):
    monkeypatch.setattr(core, "ENV", {})
    _fake_geoapify(monkeypatch, 3)
    m = D.distance_matrix([A, B_, C], "walk")
    assert m["method"] == "estimate" and "RuntimeError" in m["note"]


def test_geoapify_errors_fall_back_to_the_estimate(cache, monkeypatch):
    monkeypatch.setattr(core, "guarded_fetch", lambda url, **kw: FetchResult(url, 402, b'{"message":"quota"}'))
    m = D.distance_matrix([A, B_, C], "walk")
    assert m["method"] == "estimate" and "ApiError" in m["note"]


def test_requests_count_against_the_trip_http_limit(cache, monkeypatch):
    calls = _fake_geoapify(monkeypatch, 3)
    budget = B.TripBudget(B.Limits(max_http_calls=1))
    with B.use(budget):
        assert D.distance_matrix([A, B_, C], "walk")["method"] == "road"
        again = D.distance_matrix([A, B_, C], "drive")              # a second real request: over the limit
    assert again["method"] == "estimate" and "BudgetExceeded" in again["note"]
    assert len(calls) == 1 and budget.http_calls == 1


def test_cache_hits_are_free_for_the_trip_limit(cache, monkeypatch):
    _fake_geoapify(monkeypatch, 3)
    D.distance_matrix([A, B_, C], "walk")
    budget = B.TripBudget(B.Limits(max_http_calls=1))
    with B.use(budget):
        for _ in range(3):
            assert D.distance_matrix([A, B_, C], "walk")["method"] == "road"
    assert budget.http_calls == 0


def test_run_adds_distance_to_center_to_every_activity_and_lodging_item(monkeypatch):
    """End to end on a committed case, offline, synthetic flights and hotels: the field is there and the output validates."""
    monkeypatch.setattr(sandbox, "_default", sandbox.Store.generated())
    monkeypatch.setattr(sandbox, "MISSES", os.devnull)
    cases = json.load(open(os.path.join(os.path.dirname(__file__), "test_cases.json")))["cases"]
    case = next(c for c in cases if c["id"] == "tokyo-5d-5000")
    try:
        out = agent.run({**case["input"], "request_id": "t"}, offline=True, data_mode_override="sandbox")
    finally:
        core.set_data_mode(None)
    items = out["activities"] + out["lodging"]
    assert len(out["activities"]) > 10 and len(out["lodging"]) > 0
    assert all(isinstance(i["distance_to_center_km"], float) and i["distance_to_center_km"] >= 0 for i in items)
    assert out["_schema_errors"] == []
    # A Tokyo activity is nowhere near 1,000 km from the Tokyo centre; a stop in the wrong city would show it.
    assert max(i["distance_to_center_km"] for i in out["lodging"]) < 100
