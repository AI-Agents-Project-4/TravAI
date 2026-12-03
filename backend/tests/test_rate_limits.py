"""Spending limits on the requests that call models (threat model T6)."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Trip
from app.ratelimit import Limit, RateLimiter
from tests.test_trip_flow import TOKYO, plan_trip


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_allows_up_to_the_limit_then_says_when_to_retry() -> None:
    clock = Clock()
    limiter = RateLimiter(clock)
    lim = Limit("trips:a", 2, 3600, "slow down")

    assert limiter.check([lim]) is None
    clock.now += 10
    assert limiter.check([lim]) is None
    refused = limiter.check([lim])

    assert refused is not None
    assert refused[0] is lim
    assert refused[1] == pytest.approx(3600 - 10)  # until the first hit leaves the window


def test_the_window_slides() -> None:
    clock = Clock()
    limiter = RateLimiter(clock)
    lim = Limit("k", 1, 60, "")
    assert limiter.check([lim]) is None
    clock.now += 59
    assert limiter.check([lim]) is not None
    clock.now += 1
    assert limiter.check([lim]) is None


def test_clients_are_counted_separately() -> None:
    limiter = RateLimiter(Clock())
    assert limiter.check([Limit("trips:a", 1, 60, "")]) is None
    assert limiter.check([Limit("trips:b", 1, 60, "")]) is None
    assert limiter.check([Limit("trips:a", 1, 60, "")]) is not None


def test_a_refused_request_uses_up_nothing() -> None:
    limiter = RateLimiter(Clock())
    mine, everyone = Limit("trips:a", 5, 60, ""), Limit("trips:all", 1, 60, "")
    assert limiter.check([mine, everyone]) is None
    for _ in range(3):
        assert limiter.check([mine, everyone]) is not None  # the global limit is full
    # Only the one allowed request counted against the client.
    assert limiter.check([mine]) is None
    assert limiter.check([mine]) is None
    assert limiter.check([mine]) is None
    assert limiter.check([mine]) is None
    assert limiter.check([mine]) is not None


def test_zero_turns_a_limit_off() -> None:
    limiter = RateLimiter(Clock())
    off = Limit("k", 0, 60, "")
    assert all(limiter.check([off]) is None for _ in range(100))


# ---- through the API --------------------------------------------------------


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    s = get_settings()
    # Generous defaults so only the limit under test can trip.
    monkeypatch.setattr(s, "trips_per_client_per_hour", 100)
    monkeypatch.setattr(s, "trips_per_day", 100)
    monkeypatch.setattr(s, "redrafts_per_client_per_hour", 100)
    monkeypatch.setattr(s, "max_active_trips", 100)
    yield s


def test_too_many_trips_from_one_client_is_429(
    no_jobs: None, client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "trips_per_client_per_hour", 2)
    assert client.post("/trips", json=TOKYO).status_code == 201
    assert client.post("/trips", json=TOKYO).status_code == 201

    response = client.post("/trips", json=TOKYO)

    assert response.status_code == 429
    assert "trips" in response.json()["detail"]
    assert int(response.headers["Retry-After"]) > 0


def test_the_daily_limit_covers_everyone(
    no_jobs: None, client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "trips_per_day", 1)
    assert client.post("/trips", json=TOKYO).status_code == 201
    response = client.post("/trips", json=TOKYO)
    assert response.status_code == 429
    assert "daily limit" in response.json()["detail"]


def test_too_many_running_trips_is_429(
    no_jobs: None,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "max_active_trips", 2)
    # With no_jobs, research never finishes, so each trip stays "researching".
    assert client.post("/trips", json=TOKYO).status_code == 201
    assert client.post("/trips", json=TOKYO).status_code == 201

    response = client.post("/trips", json=TOKYO)

    assert response.status_code == 429
    assert "try again" in response.json()["detail"]
    assert db_session.query(Trip).count() == 2  # the refused trip wasn't stored


def test_proceed_waits_when_too_many_trips_are_running(
    no_jobs: None,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "max_active_trips", 1)
    risky = client.post("/trips", json={**TOKYO, "destination": "Lviv, Ukraine"})
    assert risky.status_code == 201 and risky.json()["warnings"]  # waiting, not running
    assert client.post("/trips", json=TOKYO).status_code == 201  # now one is running

    trip_id = risky.json()["trip_id"]
    assert client.post(f"/trips/{trip_id}/proceed").status_code == 429
    trip = db_session.get(Trip, uuid.UUID(trip_id))
    assert trip is not None and trip.status == "awaiting_confirmation"  # can try again


def test_too_many_redrafts_is_429(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "redrafts_per_client_per_hour", 1)
    trip_id = plan_trip(client, TOKYO)
    plan = client.get(f"/trips/{trip_id}/plans").json()["plans"][0]
    body = {"days": plan["days"], "removed_option_ids": []}

    assert client.post(f"/plans/{plan['id']}/redraft", json=body).status_code == 200
    response = client.post(f"/plans/{plan['id']}/redraft", json=body)

    assert response.status_code == 429
    assert "redrafts" in response.json()["detail"]
    # Saving doesn't call a model, so it isn't limited.
    assert client.put(f"/plans/{plan['id']}", json=plan).status_code == 200
