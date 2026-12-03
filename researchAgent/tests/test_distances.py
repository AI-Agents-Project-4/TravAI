"""Distances: the free distance_to_center_km field and the on-demand distance matrix (research/distances.py).
No network: Geoapify is faked."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from research import distances as D, sources
from research.core import CacheMiss

PARIS, LONDON = (48.8566, 2.3522), (51.5074, -0.1278)


def test_haversine_known_distance():
    assert abs(D.haversine_km(PARIS, LONDON) - 343.5) < 2
    assert D.haversine_km(PARIS, PARIS) == 0


def test_center_distance_is_to_the_nearest_stop_rounded_up_and_skips_items_without_location():
    stops = [{"lat": 48.8566, "lon": 2.3522}, {"lat": 51.5074, "lon": -0.1278}]
    near_london = {"id": "a", "location": {"lat": 51.51, "lng": -0.13}}
    near_paris = {"id": "b", "location": {"lat": 48.86, "lng": 2.35}}
    nowhere = {"id": "c"}
    D.annotate_center_distances([near_london, near_paris, nowhere], stops)
    assert 0 < near_london["distance_to_center_km"] < 1 and 0 < near_paris["distance_to_center_km"] < 1   # not the 340 km to the other city
    assert "distance_to_center_km" not in nowhere
    exact = {"id": "d", "location": {"lat": 48.8566, "lng": 2.3522}}
    D.annotate_center_distances([exact], stops)
    assert exact["distance_to_center_km"] == 0
    assert D._up(0.3) == 0.3 and D._up(0.31) == 0.4          # rounds up, ignores float noise


def test_credit_estimate_follows_geoapifys_formula_per_request():
    assert D.estimate_credits(5, 5) == 25                       # max 5 x min(5, 10)
    assert D.estimate_credits(30, 30) == 300
    assert D.estimate_credits(31, 31) == 310                    # exactly one request
    assert D.estimate_credits(62, 62) == 4 * 310                # four requests
    assert D.estimate_credits(1, 100) == 100 * 1


def test_estimate_matrix_never_undercuts_the_straight_line():
    pts = [PARIS, LONDON, (48.9, 2.4)]
    m = D.estimate_matrix(pts, "walk")
    assert m["method"] == "estimate" and m["credits_used"] == 0
    assert all(m["km"][i][i] == 0 and m["minutes"][i][i] == 0 for i in range(3))
    assert m["km"][0][1] >= D.haversine_km(PARIS, LONDON) * D.DETOUR_FACTOR
    assert m["minutes"][0][1] >= m["km"][0][1] / D.SPEED_KMH["walk"] * 60 - 1       # rounded up, never down


def _fake_matrix(calls):
    def fake(src, tgt, mode, offline):
        calls.append((len(src), len(tgt), mode))
        assert len(src) * len(tgt) <= 1000
        return [[None if s == t else {"distance": D.haversine_km(s, t) * 1100, "time": D.haversine_km(s, t) * 700}
                 for t in tgt] for s in src]
    return fake


def test_road_matrix_chunks_requests_and_fills_every_pair(monkeypatch):
    calls = []
    monkeypatch.setattr(sources, "route_matrix", _fake_matrix(calls))
    pts = [(48.0 + i * 0.001, 2.0 + i * 0.002) for i in range(40)]
    m = D.distance_matrix(pts, "walk", max_credits=100000)
    assert m["method"] == "road" and len(calls) == 4                      # 40 points = 31 + 9 per axis -> 2 x 2 requests
    assert m["credits_used"] == D.estimate_credits(40, 40)
    assert all(m["km"][i][j] is not None for i in range(40) for j in range(40))
    assert all(m["km"][i][i] == 0 for i in range(40))
    assert m["km"][0][39] >= D.haversine_km(pts[0], pts[39]) * 1.1        # rounded up, from the fake road factor


def test_unroutable_pair_is_none_not_zero(monkeypatch):
    monkeypatch.setattr(sources, "route_matrix", lambda s, t, mode, off: [[None for _ in t] for _ in s])
    m = D.distance_matrix([PARIS, LONDON], "drive")
    assert m["method"] == "road" and m["km"][0][1] is None and m["minutes"][1][0] is None


def test_falls_back_to_a_labelled_estimate_instead_of_raising(monkeypatch):
    def boom(*a):
        raise CacheMiss("offline and not cached")
    monkeypatch.setattr(sources, "route_matrix", boom)
    m = D.distance_matrix([PARIS, LONDON], "walk", offline=True)
    assert m["method"] == "estimate" and "CacheMiss" in m["note"] and m["km"][0][1] > 0


def test_over_the_credit_cap_makes_no_request(monkeypatch):
    calls = []
    monkeypatch.setattr(sources, "route_matrix", _fake_matrix(calls))
    pts = [(48.0 + i * 0.001, 2.0) for i in range(70)]
    m = D.distance_matrix(pts, "walk")                                    # default cap 1000, this would cost 2296
    assert m["method"] == "estimate" and calls == [] and "over the limit" in m["note"]
    assert D.distance_matrix(pts[:20], "walk", use_roads=False)["method"] == "estimate"


def test_transit_has_no_routing_so_it_is_an_estimate(monkeypatch):
    monkeypatch.setattr(sources, "route_matrix", lambda *a: pytest.fail("must not call Geoapify for transit"))
    m = D.distance_matrix([PARIS, LONDON], "transit")
    assert m["method"] == "estimate" and "no routing" in m["note"]


def test_matrix_for_items_keeps_ids_and_reports_skipped(monkeypatch):
    monkeypatch.setattr(sources, "route_matrix", _fake_matrix([]))
    items = [{"id": "x", "location": {"lat": 48.85, "lng": 2.35}}, {"id": "y"}, {"id": "z", "location": {"lat": 48.86, "lng": 2.36}}]
    m = D.matrix_for_items(items, "walk")
    assert m["ids"] == ["x", "z"] and m["skipped"] == ["y"] and len(m["km"]) == 2


def test_route_matrix_request_shape_and_parsing(monkeypatch):
    seen = {}
    def fake_http(method, url, body=None, headers=None, **kw):
        seen.update(method=method, url=url, body=body)
        return {"sources_to_targets": [[{"distance": 0, "time": 0}, {"distance": 1500, "time": 600}],
                                       [{"distance": 1400, "time": 580}, None]]}
    monkeypatch.setattr(sources, "http", fake_http)
    cells = sources.route_matrix([(48.85, 2.35), (48.86, 2.36)], [(48.85, 2.35), (48.87, 2.37)], "walk", True)
    assert seen["method"] == "POST" and seen["url"].startswith("https://api.geoapify.com/v1/routematrix")
    assert seen["body"]["mode"] == "walk" and seen["body"]["sources"][0] == {"location": [2.35, 48.85]}   # lon first
    assert cells[0][1] == {"distance": 1500.0, "time": 600.0} and cells[1][1] is None
    with pytest.raises(ValueError):
        sources.route_matrix([(0, 0)] * 40, [(0, 0)] * 40, "walk", True)                # 1,600 cells


def test_detour_factor_is_larger_for_short_hops_and_never_below_the_long_distance_factor():
    fs = [D.detour_factor(k) for k in (0.1, 0.6, 1.5, 2.0, 10, 500)]
    assert fs == sorted(fs, reverse=True) and fs[-1] == D.DETOUR_FACTOR == D.detour_factor(2.0)


def test_estimate_never_undercuts_a_real_geoapify_walking_matrix():
    """Regression for a real finding: a flat x1.4 undercut the routed distance for short hops (down to 0.75 of it).
    The fixture is a live Geoapify walking matrix, 32 points over central Paris (992 pairs), recorded 2026-11-29."""
    import json
    fx = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "geoapify_matrix_paris_walk.json")))
    pts, road = [tuple(p) for p in fx["points"]], fx["km"]
    est = D.estimate_matrix(pts, fx["mode"])["km"]
    n = len(pts)
    under = [(i, j, est[i][j], road[i][j]) for i in range(n) for j in range(n) if i != j and est[i][j] < road[i][j]]
    assert not under, f"{len(under)} of {n * (n - 1)} pairs undercut road distance, e.g. {under[:3]}"
    # and it is not absurdly high either: on average within 60% above the road distance
    ratios = [est[i][j] / road[i][j] for i in range(n) for j in range(n) if i != j and road[i][j]]
    assert sum(ratios) / len(ratios) < 1.6
