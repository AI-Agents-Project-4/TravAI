"""How long to leave between two items in a day: an estimate that errs long.

Free and offline: straight-line distance between the options' coordinates, scaled up
for detours, at slow speeds, plus a safety margin. No routing API is called, so this
runs the same in tests, the eval and production.

Why it errs long: a buffer that is too short makes the traveler miss a timed entry or
a train; one that is a little too long costs a few minutes at a cafe. Every step rounds
in the traveler's favor:

1. Road distance = straight line x a detour factor (2.1 for short hops, down to 1.5).
   The factors sit above the worst ratio the research agent measured on a live walking
   matrix of central Paris (researchAgent/research/distances.py).
2. Walking at 4 km/h; public transit at 15 km/h plus 10 minutes to reach a stop and
   wait; driving at 25 km/h plus 10 minutes to park. The traveler takes the quicker of
   walking and riding.
3. The result is multiplied by TRAVEL_MARGIN, gets SLACK_MINUTES on top for small delays
   (a missed light, finding the entrance), and is rounded up to ROUND_TO minutes. Never
   less than MIN_BUFFER_MINUTES, even next door.
4. If either end has no coordinates, UNKNOWN_BUFFER_MINUTES: long, since it could be
   across town.
"""

from __future__ import annotations

import math

from app.agents.planner.types import Item

Point = tuple[float, float]

# Straight line -> road distance (same steps as researchAgent/research/distances.py).
DETOUR_STEPS = ((0.5, 2.1), (1.0, 2.0), (2.0, 1.7))  # (straight-line km below, factor)
DETOUR_FACTOR = 1.5  # at 2 km and beyond

WALK_KMH = 4.0
RIDE_KMH = {"fly": 15.0, "drive": 25.0}  # transit in the city, or the car on a drive trip
RIDE_OVERHEAD_MINUTES = 10  # walk to the stop and wait, or park
WALK_ONLY_KM = 1.0  # road distance under this: just walk

TRAVEL_MARGIN = 1.2  # 20% on top of the estimate
SLACK_MINUTES = 5  # small delays
ROUND_TO = 5
MIN_BUFFER_MINUTES = 10  # leaving one place and getting into the next
UNKNOWN_BUFFER_MINUTES = 45  # no coordinates: could be anywhere in town


def haversine_km(a: Point, b: Point) -> float:
    """Great-circle distance in km between two (lat, lng) points."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(h))


def detour_factor(straight_km: float) -> float:
    for below, factor in DETOUR_STEPS:
        if straight_km < below:
            return factor
    return DETOUR_FACTOR


def point(item: Item | None) -> Point | None:
    if item is None or item.lat is None or item.lng is None:
        return None
    return (item.lat, item.lng)


def raw_minutes(a: Point, b: Point, transport_mode: str = "fly") -> float:
    """Door-to-door minutes by the quicker of walking and riding, before the margin."""
    road_km = haversine_km(a, b)
    road_km *= detour_factor(road_km)
    walk = road_km / WALK_KMH * 60
    if road_km < WALK_ONLY_KM:
        return walk
    ride = road_km / RIDE_KMH.get(transport_mode, RIDE_KMH["fly"]) * 60 + RIDE_OVERHEAD_MINUTES
    return min(walk, ride)


def buffer_minutes(a: Point | None, b: Point | None, transport_mode: str = "fly") -> int:
    """Minutes to leave between leaving `a` and starting at `b`, rounded up, never short."""
    if a is None or b is None:
        return UNKNOWN_BUFFER_MINUTES
    padded = raw_minutes(a, b, transport_mode) * TRAVEL_MARGIN + SLACK_MINUTES
    rounded = math.ceil(padded / ROUND_TO) * ROUND_TO
    return max(MIN_BUFFER_MINUTES, rounded)
