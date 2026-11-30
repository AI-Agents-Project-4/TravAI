"""Limits on the requests that spend money (threat model T6, denial of wallet).

Starting a trip runs the research agent and the planner model; a redraft runs the
planner model. Without limits, one client (or a loop) could burn the API budget.

The counts live in memory, so they hold for one server process and reset on a
restart. That's enough for the class demo (one uvicorn process). Several processes
or servers would need a shared store (Postgres or Redis) instead.

The client is identified by the address the request came from. Behind a proxy
every request has the proxy's address; we don't trust X-Forwarded-For, because a
client can set it to anything.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from app.config import get_settings

HOUR = 3600.0
DAY = 86400.0


@dataclass(frozen=True)
class Limit:
    key: str  # what is counted, e.g. "trips:203.0.113.5"
    max_hits: int  # 0 or less turns the limit off
    window_seconds: float
    message: str  # shown to the user when the limit is hit


class RateLimiter:
    """Sliding-window counters, kept in memory."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, limits: Sequence[Limit]) -> tuple[Limit, float] | None:
        """Count one hit against every limit, or against none.

        Returns None when the request is allowed (the hit is recorded for every
        limit), or the first limit that's full and the seconds until it has room
        (nothing is recorded, so a refused request doesn't use up the allowance).
        """
        with self._lock:
            now = self._clock()
            active = [lim for lim in limits if lim.max_hits > 0]
            for lim in active:
                hits = self._window(lim, now)
                if len(hits) >= lim.max_hits:
                    return lim, max(hits[0] + lim.window_seconds - now, 1.0)
            for lim in active:
                self._hits[lim.key].append(now)
            return None

    def _window(self, lim: Limit, now: float) -> deque[float]:
        hits = self._hits.setdefault(lim.key, deque())
        while hits and hits[0] <= now - lim.window_seconds:
            hits.popleft()
        return hits


@lru_cache
def get_rate_limiter() -> RateLimiter:
    """FastAPI dependency: one limiter per process (tests swap in a fresh one)."""
    return RateLimiter()


Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]


def client_id(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def too_many(message: str, retry_after: float) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        message,
        headers={"Retry-After": str(math.ceil(retry_after))},
    )


def _enforce(limiter: RateLimiter, limits: Sequence[Limit]) -> None:
    refused = limiter.check(limits)
    if refused is not None:
        lim, retry_after = refused
        raise too_many(lim.message, retry_after)


def limit_new_trips(request: Request, limiter: Limiter) -> None:
    """Dependency for POST /trips."""
    s = get_settings()
    _enforce(
        limiter,
        [
            Limit(
                f"trips:{client_id(request)}",
                s.trips_per_client_per_hour,
                HOUR,
                "You've started a lot of trips in the last hour. Please wait a bit and try again.",
            ),
            Limit(
                "trips:all",
                s.trips_per_day,
                DAY,
                "TravAI has reached its daily limit of new trips. Please try again tomorrow.",
            ),
        ],
    )


def limit_redrafts(request: Request, limiter: Limiter) -> None:
    """Dependency for POST /plans/{id}/redraft."""
    s = get_settings()
    _enforce(
        limiter,
        [
            Limit(
                f"redrafts:{client_id(request)}",
                s.redrafts_per_client_per_hour,
                HOUR,
                "You've asked for a lot of redrafts in the last hour. Please wait a bit and try again.",
            )
        ],
    )
