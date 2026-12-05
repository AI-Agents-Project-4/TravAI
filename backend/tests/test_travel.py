"""Travel-time buffers between items: estimated from coordinates, and never short."""

from dataclasses import replace

import pytest

from app.agents.planner import travel
from app.agents.planner.rules import Assembler, Catalog, PlanInput
from app.agents.planner.types import Item, Scheduled
from tests.test_planner import RESEARCH, catalog_items, trip

HOTEL = (35.6812, 139.7671)  # Tokyo Station


def north(km: float, of: tuple[float, float] = HOTEL) -> tuple[float, float]:
    """A point `km` straight north of `of` (1 degree of latitude is about 111.2 km)."""
    return (of[0] + km / 111.195, of[1])


def minutes(clock: str | None) -> int:
    assert clock is not None
    h, m = clock.split(":")
    return int(h) * 60 + int(m)


# ---- the estimate ------------------------------------------------------------


@pytest.mark.parametrize("km", [0.05, 0.3, 0.8, 1.5, 3, 8, 20, 60])
def test_buffer_is_longer_than_the_estimate_it_pads(km: float) -> None:
    raw = travel.raw_minutes(HOTEL, north(km))
    buffer = travel.buffer_minutes(HOTEL, north(km))
    assert buffer >= raw * travel.TRAVEL_MARGIN + travel.SLACK_MINUTES
    assert buffer % travel.ROUND_TO == 0


@pytest.mark.parametrize("km", [0.2, 0.8, 1.5, 3, 8, 20])
def test_buffer_is_slower_than_a_brisk_walk_or_a_fast_ride(km: float) -> None:
    """Real door-to-door trips are rarely this quick, so the buffer should beat both."""
    road_km = km * 1.2  # a mild detour
    brisk_walk = road_km / 5.0 * 60
    fast_ride = road_km / 30.0 * 60 + 5
    assert travel.buffer_minutes(HOTEL, north(km)) >= min(brisk_walk, fast_ride)


def test_buffer_grows_with_distance() -> None:
    buffers = [travel.buffer_minutes(HOTEL, north(km)) for km in (0.1, 0.5, 1, 2, 5, 10, 30)]
    assert buffers == sorted(buffers)
    assert buffers[0] < buffers[-1]


def test_next_door_still_gets_the_minimum() -> None:
    assert travel.buffer_minutes(HOTEL, HOTEL) == travel.MIN_BUFFER_MINUTES


def test_unknown_location_gets_a_long_buffer() -> None:
    assert travel.buffer_minutes(HOTEL, None) == travel.UNKNOWN_BUFFER_MINUTES
    assert travel.buffer_minutes(None, HOTEL) == travel.UNKNOWN_BUFFER_MINUTES
    assert travel.buffer_minutes(HOTEL, north(3)) <= travel.UNKNOWN_BUFFER_MINUTES


def test_a_one_km_hop() -> None:
    # 1 km straight -> 1.7 km road. Walk 25.5 min, ride 6.8 + 10 = 16.8 min.
    # 16.8 x 1.2 + 5 = 25.2 -> 30.
    assert travel.buffer_minutes(HOTEL, north(1)) == 30


# ---- in the schedule ---------------------------------------------------------


def located(items: list[Item], where: dict[str, tuple[float, float]]) -> list[Item]:
    return [
        replace(i, lat=where[i.id][0], lng=where[i.id][1]) if i.id in where else i for i in items
    ]


def assemble(items: list[Item], days: dict[int, list[Scheduled]]) -> dict[int, list[Scheduled]]:
    cat = Catalog(items, trip(), RESEARCH)
    draft, _ = Assembler(cat).assemble(PlanInput("T", "S", "flight-cheap", ["hotel-cheap"], days))
    return {d.day: d.items for d in draft.days}


def test_each_item_starts_after_travel_from_the_last_one() -> None:
    near, far = north(0.4), north(6)
    items = located(catalog_items(), {"hotel-cheap": HOTEL, "act-1": near, "act-2": far})
    day = assemble(items, {2: [Scheduled("act-1"), Scheduled("act-2")]})[2]
    by_id = {s.option_id: s for s in day}
    first, second = by_id["act-1"], by_id["act-2"]
    assert minutes(first.start_time) == 9 * 60 + travel.buffer_minutes(HOTEL, near)
    gap = minutes(second.start_time) - minutes(first.end_time)
    assert gap == travel.buffer_minutes(near, far)
    assert gap > travel.buffer_minutes(HOTEL, near)  # farther apart, more time


def test_opening_hours_are_checked_against_the_arrival_time() -> None:
    far = north(10)
    items = located(catalog_items(), {"hotel-cheap": HOTEL, "closed-wed": far})
    # Day 2 is a Thursday; it opens at 09:00, but it's 10 km from the hotel.
    day = assemble(items, {2: [Scheduled("closed-wed")]})[2]
    start = minutes(next(s for s in day if s.option_id == "closed-wed").start_time)
    assert start == 9 * 60 + travel.buffer_minutes(HOTEL, far)
    assert start > 9 * 60


def test_arrival_transfer_starts_the_day_without_travel() -> None:
    items = located(catalog_items(), {"hotel-cheap": HOTEL})
    day1 = assemble(items, {})[1]
    assert day1[0].option_id == "transfer"
    assert day1[0].start_time == "09:00"


def test_a_day_trip_only_gets_the_minimum_buffer() -> None:
    """Its duration already includes the round trip from the base."""
    items = located(catalog_items(), {"hotel-cheap": HOTEL, "day-trip": north(80)})
    day = assemble(items, {2: [Scheduled("day-trip")]})[2]
    trip_item = next(s for s in day if s.option_id == "day-trip")
    assert minutes(trip_item.start_time) == 9 * 60 + travel.MIN_BUFFER_MINUTES
    assert trip_item.travel_minutes == travel.MIN_BUFFER_MINUTES
    assert trip_item.travel_from == "hotel" and trip_item.travel_basis is None


# ---- what the UI is told (api-contract `travel_*`) ---------------------------


def test_each_item_says_how_long_and_from_where() -> None:
    near, far = north(0.4), north(6)
    items = located(catalog_items(), {"hotel-cheap": HOTEL, "act-1": near, "act-2": far})
    by_id = {
        s.option_id: s for s in assemble(items, {2: [Scheduled("act-1"), Scheduled("act-2")]})[2]
    }
    first, second = by_id["act-1"], by_id["act-2"]
    assert (first.travel_minutes, first.travel_from, first.travel_basis) == (
        travel.buffer_minutes(HOTEL, near),
        "hotel",
        "distance",
    )
    assert (second.travel_minutes, second.travel_from, second.travel_basis) == (
        travel.buffer_minutes(near, far),
        "previous_stop",
        "distance",
    )
    # The reported minutes are the gap the schedule actually leaves.
    assert minutes(second.start_time) - minutes(first.end_time) == second.travel_minutes


def test_a_place_with_no_coordinates_is_labeled_unknown() -> None:
    items = located(catalog_items(), {"hotel-cheap": HOTEL})  # act-1 has no location
    item = next(s for s in assemble(items, {2: [Scheduled("act-1")]})[2] if s.option_id == "act-1")
    assert item.travel_minutes == travel.UNKNOWN_BUFFER_MINUTES
    assert item.travel_basis == "unknown_location"


def test_arrival_has_no_travel_and_departure_goes_via_the_hotel() -> None:
    items = located(catalog_items(), {"hotel-cheap": HOTEL, "act-1": north(2), "transfer": HOTEL})
    days = assemble(items, {3: [Scheduled("act-1")]})
    arrival = days[1][0]
    assert arrival.option_id == "transfer"
    assert (arrival.travel_minutes, arrival.travel_from, arrival.travel_basis) == (0, None, None)
    departure = days[3][-1]
    assert departure.option_id == "transfer"
    assert departure.travel_from == "via_hotel"
    assert departure.travel_minutes == travel.buffer_minutes(north(2), HOTEL)


def test_departure_straight_from_the_hotel_says_hotel() -> None:
    items = located(catalog_items(), {"hotel-cheap": HOTEL, "transfer": HOTEL})
    departure = assemble(items, {})[3][-1]
    assert departure.option_id == "transfer"
    assert departure.travel_from == "hotel"
    assert departure.travel_minutes == travel.MIN_BUFFER_MINUTES
