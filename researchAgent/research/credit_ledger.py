"""A local tally of the Geoapify credits this machine has spent, so we know where we stand without waiting for
Geoapify's dashboard (which lags by hours) and can refuse to overspend.

What it counts: **road distance matrices** (research/distances.py), the one Geoapify call that can cost hundreds of credits.
Every real request is appended to `credit_ledger.jsonl` (gitignored) with its credit cost from Geoapify's published formula.
Cache hits cost nothing and are not recorded.

What it does NOT count, so read the numbers as a floor:
* Other Geoapify calls (places, geocoding, routing). They cost about 1 credit each. `RESERVE` (default 500 of the 3,000)
  is held back for them, so a matrix is refused before the day's allowance is gone.
* Other machines. The free plan's 3,000 credits a day belong to the API key, which teammates share. This file only knows
  this machine. Add what others spent with `python3 scripts/credits.py add N --note "who/what"`.
* The real charge. The cost is the formula's figure, not a number Geoapify reported. Compare with the dashboard once it
  updates and correct drift with `credits.py add` (negative numbers are allowed).

"Today" is the UTC calendar day. Geoapify's reset time is not documented where we looked; if the dashboard disagrees, say so
in TODO.md and change `today()`.

Settings (environment or .env): GEOAPIFY_DAILY_CREDITS (default 3000), GEOAPIFY_CREDIT_RESERVE (default 500).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Optional

from . import core

LEDGER_PATH = os.path.join(core.ROOT, "credit_ledger.jsonl")
DEFAULT_DAILY = 3000
DEFAULT_RESERVE = 500


def _setting(name: str, default: int) -> int:
    raw = os.environ.get(name) or core.ENV.get(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        raise RuntimeError(f"{name} must be a whole number, got {raw!r}")


def daily_limit() -> int:
    return _setting("GEOAPIFY_DAILY_CREDITS", DEFAULT_DAILY)


def reserve() -> int:
    return _setting("GEOAPIFY_CREDIT_RESERVE", DEFAULT_RESERVE)


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def record(credits: float, kind: str = "matrix", note: Optional[str] = None, **extra) -> dict:
    """Append one spend (or a correction, if negative). One short line per call, appended in a single write, so two
    processes on this machine do not tear each other's lines."""
    row = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "day": today(), "credits": credits, "kind": kind}
    if note:
        row["note"] = note
    row.update(extra)
    with open(LEDGER_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def _rows() -> list[dict]:
    if not os.path.exists(LEDGER_PATH):
        return []
    rows = []
    with open(LEDGER_PATH, encoding="utf-8") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue          # a torn or hand-edited line must not stop a run
    return rows


def spent(day: Optional[str] = None) -> float:
    day = day or today()
    return sum(r.get("credits", 0) for r in _rows() if r.get("day") == day)


def available_for_matrices(day: Optional[str] = None) -> float:
    """Credits a matrix may still use today: the daily limit, minus the reserve for other calls, minus what is recorded."""
    return max(0.0, daily_limit() - reserve() - spent(day))


def can_spend(credits: float) -> tuple:
    """(ok, reason). Refuse when the spend would eat into the reserve."""
    avail = available_for_matrices()
    if credits <= avail:
        return True, ""
    return False, (f"it needs about {credits:g} credits but only {avail:g} are left today "
                   f"({spent():g} recorded of {daily_limit()}, {reserve()} held back for other calls)")


def summary(day: Optional[str] = None) -> dict:
    day = day or today()
    by_kind: dict = {}
    for r in _rows():
        if r.get("day") == day:
            by_kind[r.get("kind", "?")] = by_kind.get(r.get("kind", "?"), 0) + r.get("credits", 0)
    s = spent(day)
    return {"day": day, "spent": s, "daily_limit": daily_limit(), "reserve": reserve(),
            "available_for_matrices": available_for_matrices(day), "by_kind": by_kind}
