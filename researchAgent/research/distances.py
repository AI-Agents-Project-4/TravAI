"""Distances between places: a cheap field on every item, and a distance matrix for the planner.

Two tools, from cheapest to most accurate. Pick by what the caller needs:

1. `annotate_center_distances(items, stops)` (free, offline). Adds `distance_to_center_km` to each activity and lodging
   option: the straight-line distance to the centre of the nearest stop, rounded UP to 0.1 km. The agent runs it on every
   trip. Use it to group activities by area and to spot far-out hotels. It is NOT a travel distance: roads are longer.

2. `distance_matrix(points, mode=...)` (on demand, spends Geoapify credits). Distance and time between every pair of
   `points`, by road when Geoapify answers and by a labelled estimate when it cannot. Meant for the planner, on the
   shortlist of items it is actually considering for a day, not on every candidate (see "Cost" below).

Never underestimate (product rule 1): straight-line figures are scaled by `detour_factor` and speeds are set slow, and
every figure is rounded up. The result says which method produced it (`method`), so a caller can show "about".

Cost of a road matrix (Geoapify Route Matrix, https://apidocs.geoapify.com/docs/route-matrix/): one request covers at
most 1,000 cells (sources x targets) and costs about max(s, t) x min(s, t, 10) credits, plus extra for very long
distances. The free plan gives 3,000 credits a day, shared by every run. A 30 x 30 matrix is one request of about 300
credits; 90 x 90 is about 9 requests and 2,900 credits, which is the whole day. `estimate_credits` says before you spend.
`distance_matrix` refuses (falls back to the estimate) when the cost is over `max_credits`.
"""
from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

from . import credit_ledger, sources
from .core import ApiError, CacheMiss
from .security.budget import BudgetExceeded

# Straight line -> road distance. Short hops detour much more than long ones (a block you must walk around, a one-way
# street, a river), so the factor shrinks with distance. Values sit above the worst ratio seen in a live Geoapify walking
# matrix of 992 pairs across central Paris (2026-11-29; fixture tests/fixtures/geoapify_matrix_paris_walk.json):
#   under 0.5 km: up to 2.05 | 0.5 to 1 km: up to 1.92 | 1 to 2 km: up to 1.60 | 2 to 4 km: up to 1.41 | beyond: about 1.2
# One city, walking only, so other cities (rivers, hills, motorways) can detour more. Rule 1: err high.
DETOUR_STEPS = ((0.5, 2.1), (1.0, 2.0), (2.0, 1.7))   # (straight-line km below, factor)
DETOUR_FACTOR = 1.5                                   # at 2 km and beyond


def detour_factor(straight_km: float) -> float:
    for below, f in DETOUR_STEPS:
        if straight_km < below:
            return f
    return DETOUR_FACTOR


# Slow on purpose (rule 1): urban driving with traffic and parking, a relaxed walking pace.
SPEED_KMH = {"walk": 4.0, "drive": 25.0, "bicycle": 10.0, "transit": 15.0}
ROAD_MODES = {"walk", "drive", "bicycle"}      # modes Geoapify can route. "transit" is estimate-only (no transit routing).
MAX_CELLS_PER_REQUEST = 1000                   # Geoapify's limit for one synchronous matrix request
CHUNK = 31                                     # 31 x 31 = 961 cells: the largest square block under the limit
DEFAULT_MAX_CREDITS = 1000


def haversine_km(a: Sequence[float], b: Sequence[float]) -> float:
    """Great-circle distance in km between two (lat, lon) points."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(h))


def _up(x: float, step: float = 0.1) -> float:
    """Round up to `step`, ignoring float noise (so 0.3 stays 0.3)."""
    return round(math.ceil(round(x / step, 6)) * step, 6) if x > 0 else 0.0


def annotate_center_distances(items: Iterable[dict], stops: Sequence[dict]) -> None:
    """Add `distance_to_center_km` (straight line, rounded up) to each item that has a location. Edits the items in place.

    `stops` are the agent's stops, each with `lat` and `lon`. An item is measured to the nearest stop centre, so a hotel
    in a trip with two cities is compared with the city it is actually in. Items with no location are left alone."""
    centres = [(s["lat"], s["lon"]) for s in stops if s.get("lat") is not None and s.get("lon") is not None]
    if not centres:
        return
    for it in items:
        loc = it.get("location") or {}
        if loc.get("lat") is None or loc.get("lng") is None:
            continue
        p = (loc["lat"], loc["lng"])
        it["distance_to_center_km"] = _up(min(haversine_km(p, c) for c in centres))


def estimate_credits(n_sources: int, n_targets: int) -> int:
    """Geoapify credits for a road matrix of this size, from their published formula, summed over the requests
    `distance_matrix` would make. Ignores the small surcharge for very long distances."""
    total = 0
    for r in _blocks(n_sources):
        for c in _blocks(n_targets):
            total += sources.matrix_request_credits(r, c)
    return total


def _blocks(n: int) -> list[int]:
    return [CHUNK] * (n // CHUNK) + ([n % CHUNK] if n % CHUNK else [])


def estimate_matrix(points: Sequence[Sequence[float]], mode: str = "walk") -> dict:
    """Distances and times from straight lines, scaled up. Free, offline, and always answers. Labelled `estimate`."""
    speed = SPEED_KMH.get(mode, SPEED_KMH["drive"])
    km, mins = [], []
    for a in points:
        row = [_up(haversine_km(a, b) * detour_factor(haversine_km(a, b))) if a is not b and tuple(a) != tuple(b) else 0.0 for b in points]
        km.append(row)
        mins.append([int(math.ceil(d / speed * 60)) if d else 0 for d in row])
    return {"method": "estimate", "mode": mode, "km": km, "minutes": mins, "credits_used": 0,
            "note": f"Straight-line distance x a detour factor of {DETOUR_FACTOR} to 2.1 (more for short hops) at {speed:g} km/h, rounded up. Not a routed distance."}


def distance_matrix(points: Sequence[Sequence[float]], mode: str = "walk", *, offline: bool = False,
                    max_credits: int = DEFAULT_MAX_CREDITS, use_roads: bool = True) -> dict:
    """Distance (km) and time (minutes) between every pair of `points`, each a (lat, lon).

    Returns {"method": "road" | "estimate", "mode", "km": [[...]], "minutes": [[...]], "credits_used", "note"}. `km[i][j]`
    is from points[i] to points[j]. A pair with no road route is None in a road matrix.

    By road (Geoapify) when `use_roads`, the mode is walk, drive or bicycle, and two limits allow it:
    * `max_credits`: the most this one call may spend (default 1000).
    * the daily ledger (research/credit_ledger.py): today's recorded spend plus this call must stay under the daily limit
      minus the reserve for other Geoapify calls.
    Only requests that are not already cached count toward either limit, and `credits_used` is what was really spent
    (0 for a replay). Every real request is written to the ledger as it succeeds.

    Otherwise, and on any Geoapify failure (no key, a cache miss when offline, a quota error, the per-trip budget),
    it returns the labelled estimate instead of raising, with the reason in `note`. Check `method`.
    """
    pts = [tuple(p) for p in points]
    if len(pts) < 2:
        return {"method": "estimate", "mode": mode, "km": [[0.0] * len(pts)] * len(pts), "minutes": [[0] * len(pts)] * len(pts),
                "credits_used": 0, "note": "Fewer than two points."}
    est = estimate_matrix(pts, mode)
    if not use_roads or mode not in ROAD_MODES:
        return {**est, "note": est["note"] + ("" if mode in ROAD_MODES else f" Mode {mode!r} has no routing.")}
    blocks = [(r0, c0, pts[r0:r0 + CHUNK], pts[c0:c0 + CHUNK]) for r0 in range(0, len(pts), CHUNK) for c0 in range(0, len(pts), CHUNK)]
    todo = [b for b in blocks if not sources.matrix_is_cached(b[2], b[3], mode)]
    cost = sum(sources.matrix_request_credits(len(b[2]), len(b[3])) for b in todo)       # cached blocks are free
    if cost > max_credits:
        return {**est, "note": est["note"] + f" A road matrix of {len(pts)} points would cost about {cost} Geoapify credits, "
                                             f"over the limit of {max_credits}."}
    ok, why = credit_ledger.can_spend(cost) if cost else (True, "")
    if not ok:
        return {**est, "note": est["note"] + f" Road routing was skipped for the daily Geoapify credit limit: {why}."}
    km = [[0.0] * len(pts) for _ in pts]
    mins = [[0] * len(pts) for _ in pts]
    spent = 0
    try:
        for r0, c0, src, tgt in blocks:
            was_cached = sources.matrix_is_cached(src, tgt, mode)
            cells = sources.route_matrix(src, tgt, mode, offline)
            if not was_cached:
                n = sources.matrix_request_credits(len(src), len(tgt))
                credit_ledger.record(n, "matrix", mode=mode, cells=len(src) * len(tgt))
                spent += n
            for i, row in enumerate(cells):
                for j, cell in enumerate(row):
                    if r0 + i == c0 + j:
                        continue
                    km[r0 + i][c0 + j] = _up(cell["distance"] / 1000) if cell else None
                    mins[r0 + i][c0 + j] = int(math.ceil(cell["time"] / 60)) if cell else None
    except (ApiError, CacheMiss, BudgetExceeded, RuntimeError) as e:
        return {**est, "credits_used": spent,
                "note": est["note"] + f" Road routing was not available ({type(e).__name__}); this is the estimate."}
    return {"method": "road", "mode": mode, "km": km, "minutes": mins, "credits_used": spent,
            "note": "Routed distances from Geoapify, rounded up." + (" Served from the cache: no credits spent." if not spent else "")}


def matrix_for_items(items: Sequence[dict], mode: str = "walk", **kw) -> dict:
    """`distance_matrix` for activities or lodging (anything with an `id` and a `location`). Adds `ids`, the item ids in
    row and column order, so `km[i][j]` is from ids[i] to ids[j]. Items without a location are left out, and listed in `skipped`."""
    kept = [i for i in items if (i.get("location") or {}).get("lat") is not None and (i.get("location") or {}).get("lng") is not None]
    skipped = [i.get("id") for i in items if i not in kept]
    res = distance_matrix([(i["location"]["lat"], i["location"]["lng"]) for i in kept], mode, **kw)
    return {**res, "ids": [i["id"] for i in kept], "skipped": skipped}
