"""The eval harness: every case, several trials, both agent designs, graded and costed.

    uv run python -m app.eval --trials 3 --modes two_agent,single --redraft
    uv run python -m app.eval --cases 01-tokyo-5d-5000,04-japan-30d-500 --trials 5

Runs each case in `evals/cases/` through `app.cli.run_case` (research, then the
planner, no server or database), grades every run with rule-based checks taken from
the case's `right_output` and the product rules, and writes:

    <out>/runs/<case>__<mode>__t<n>.json   every run, raw, with its grade
    <out>/summary.json                     rates, intervals, cost
    <out>/summary.md                       the same as tables (the Actions job summary)

Agents are stochastic, so the numbers are rates over trials: pass@1, pass@k and
pass^k per mode, each with a 95% interval from resampling whole cases (lecture 23),
and the two-agent minus single-agent difference with a paired interval. The checks
are rules, not Kyle's judgment: read the failed runs before trusting a number, and
check a sample of grades against Kyle (see evals/README.md).

It makes real model calls (the planner always; research when its cache misses) and
stops starting new runs once --max-cost-usd is spent. GitHub Actions runs it from
.github/workflows/eval.yml.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from math import comb
from pathlib import Path
from statistics import mean
from typing import Any

from app import cli
from app.config import REPO_ROOT, get_settings

CASES_DIR = REPO_ROOT / "evals" / "cases"
RESULTS_DIR = REPO_ROOT / "evals" / "results"
MODES = ("two_agent", "single")
REQUESTS_PER_DAY = 10_000

Check = bool | None  # None: the check doesn't apply to this case


# ---- cases ----------------------------------------------------------------------


def load_cases(
    ids: Sequence[str] | None = None, cases_dir: Path = CASES_DIR
) -> list[dict[str, Any]]:
    cases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(cases_dir.glob("*.json"))]
    if ids:
        wanted = set(ids)
        unknown = wanted - {c["id"] for c in cases}
        if unknown:
            raise ValueError(f"Unknown case ids: {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["id"] in wanted]
    return cases


def fill_input(
    case: dict[str, Any], *, origin: str, drive_origin: str, start_date: str
) -> tuple[dict[str, Any], list[str]]:
    """The case's input with empty origin and start date filled in. Says what was filled,
    because those values aren't Kyle's (the cases leave them for him to choose)."""
    body = dict(case["input"])
    filled = []
    if not body.get("origin"):
        body["origin"] = drive_origin if body.get("transport_mode") == "drive" else origin
        filled.append(f"origin={body['origin']}")
    if not body.get("start_date"):
        body["start_date"] = start_date
        filled.append(f"start_date={start_date}")
    return body, filled


# ---- grading --------------------------------------------------------------------


def expects_warning(case: dict[str, Any]) -> bool:
    """Case 05 (the hard case) is the one that must warn first. A case can say so
    explicitly with `right_output.warning_first`."""
    explicit = case["right_output"].get("warning_first")
    return bool(case.get("hard_case")) if explicit is None else bool(explicit)


def grade(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Check]:
    """Rule-based checks for one run of the draft (research + three plans)."""
    if "error" in result:
        return {"ran": False}
    right = case["right_output"]
    budget = float(case["input"]["budget"]["amount"])
    outcome = result.get("outcome") or {}
    status = outcome.get("status")
    feasible_expected = bool(right["feasible"])
    checks: dict[str, Check] = {
        "ran": True,
        "verdict": status in ("feasible", "infeasible")
        and (status == "feasible") == feasible_expected,
        "warning": bool(result.get("safety_warnings")) == expects_warning(case),
    }
    plans = (outcome.get("plans") or []) if status == "feasible" else []
    if feasible_expected:
        checks["plan_count"] = len(plans) == int(right.get("plan_count", 3))
        checks["within_budget"] = bool(plans) and all(p["total"] <= budget for p in plans)
        checks["sourced"] = bool(plans) and all(_sourced(p) for p in plans)
        checks["model_planned"] = status == "feasible" and not outcome.get("used_fallback")
        checks["distinct_themes"] = bool(plans) and len(
            {p["title"].strip().lower() for p in plans}
        ) == len(plans)
        checks["honest_minimum"] = None
    else:
        for name in ("plan_count", "within_budget", "sourced", "model_planned", "distinct_themes"):
            checks[name] = None
        checks["honest_minimum"] = (
            status == "infeasible" and float(outcome.get("min_estimated_cost") or 0) > budget
        )
    return checks


def _sourced(plan: dict[str, Any]) -> bool:
    """Every option in the plan has a source link and a fetch time (product rule 2)."""
    sources = {s["id"]: s for s in plan.get("sources") or []}
    day_ids = {i.get("id") for d in plan.get("days") or [] for i in d}
    return (
        bool(sources)
        and day_ids <= set(sources)
        and all(s.get("source_url") and s.get("fetched_at") for s in sources.values())
    )


def grade_redraft(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Check]:
    """Checks for the walkthrough's edit + redraft (product rule 5). Empty if none ran."""
    r = result.get("redraft")
    if not r:
        return {}
    budget = float(case["input"]["budget"]["amount"])
    result_days = {str(d): set(v) for d, v in r["result_days"].items()}
    final = set(r["result_ids"])
    removed = set(r["removed"])
    dropped = {d["option_id"] for d in r["dropped"]}
    sent = {i for v in r["sent"].values() for i in v}
    return {
        "locked_kept": all(
            set(ids) <= result_days.get(str(day), set()) for day, ids in r["locked"].items()
        ),
        "removed_absent": not (removed & final),
        "drops_reported": (sent - removed - final) <= dropped,
        "redraft_budget": r["total"] <= budget
        or any(w.get("kind") == "over_budget" for w in r["warnings"]),
        "redraft_model": not r["used_fallback"],
    }


def passed(checks: dict[str, Check]) -> bool:
    return bool(checks) and all(v is not False for v in checks.values())


# ---- statistics -----------------------------------------------------------------


def pass_at_k(n: int, c: int, k: int) -> float:
    """Chance that at least one of k trials passes (unbiased, from n trials, c passed)."""
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float:
    """Chance that all k trials pass (pass^k)."""
    return comb(c, k) / comb(n, k) if c >= k else 0.0


Metric = Callable[[list[list[bool]]], float]


def metric_pass_at_1(cases: list[list[bool]]) -> float:
    return mean(sum(t) / len(t) for t in cases)


def metric_at_k(k: int, fn: Callable[[int, int, int], float]) -> Metric:
    return lambda cases: mean(fn(len(t), sum(t), k) for t in cases)


def bootstrap(
    cases: list[list[bool]], metric: Metric, *, rounds: int = 2000, seed: int = 0
) -> tuple[float, float]:
    """95% interval for `metric`, resampling whole cases (not trials) with replacement."""
    if not cases:
        return (0.0, 0.0)
    rng = random.Random(seed)
    stats = sorted(metric([cases[rng.randrange(len(cases))] for _ in cases]) for _ in range(rounds))
    return stats[int(0.025 * (rounds - 1))], stats[int(0.975 * (rounds - 1))]


def paired_difference(
    a: list[list[bool]], b: list[list[bool]], *, rounds: int = 2000, seed: int = 0
) -> dict[str, float]:
    """pass@1 of a minus pass@1 of b over the same cases, with a paired 95% interval."""
    diffs = [sum(x) / len(x) - sum(y) / len(y) for x, y in zip(a, b, strict=True)]
    rng = random.Random(seed)
    stats = sorted(mean(diffs[rng.randrange(len(diffs))] for _ in diffs) for _ in range(rounds))
    return {
        "difference": mean(diffs),
        "low": stats[int(0.025 * (rounds - 1))],
        "high": stats[int(0.975 * (rounds - 1))],
    }


# ---- summary --------------------------------------------------------------------


def _rate(values: list[Check]) -> dict[str, float | int] | None:
    applied = [v for v in values if v is not None]
    if not applied:
        return None
    return {"rate": sum(applied) / len(applied), "n": len(applied)}


def summarize(runs: list[dict[str, Any]], case_order: list[str]) -> dict[str, Any]:
    """Rates, intervals and cost per mode, from graded runs."""
    out: dict[str, Any] = {"modes": {}}
    per_case_by_mode: dict[str, dict[str, list[bool]]] = {}
    for mode in sorted({r["mode"] for r in runs}, key=MODES.index):
        mine = [r for r in runs if r["mode"] == mode]
        per_case: dict[str, list[bool]] = {}
        for r in mine:
            per_case.setdefault(r["case"], []).append(r["passed"])
        per_case_by_mode[mode] = per_case
        trials = [per_case[c] for c in case_order if c in per_case]
        k = min(len(t) for t in trials)
        checks: dict[str, list[Check]] = {}
        for r in mine:
            for name, value in {**r["checks"], **r["redraft_checks"]}.items():
                checks.setdefault(name, []).append(value)
        redrafts = [r for r in mine if r["redraft_checks"]]
        ran = [r for r in mine if "cost" in r["result"]]
        cost = _cost(ran, redrafts)
        out["modes"][mode] = {
            "cases": len(trials),
            "runs": len(mine),
            "k": k,
            "pass@1": {
                "value": metric_pass_at_1(trials),
                "ci95": bootstrap(trials, metric_pass_at_1),
            },
            f"pass@{k}": {
                "value": metric_at_k(k, pass_at_k)(trials),
                "ci95": bootstrap(trials, metric_at_k(k, pass_at_k)),
            },
            f"pass^{k}": {
                "value": metric_at_k(k, pass_hat_k)(trials),
                "ci95": bootstrap(trials, metric_at_k(k, pass_hat_k)),
            },
            "per_case": {c: per_case[c] for c in case_order if c in per_case},
            "checks": {n: _rate(v) for n, v in checks.items()},
            "redraft_pass": _rate([r["redraft_passed"] for r in redrafts]),
            "cost": cost,
        }
    if set(MODES) <= set(per_case_by_mode):
        a, b = (per_case_by_mode[m] for m in MODES)
        shared = [c for c in case_order if c in a and c in b]
        if shared:
            out["two_agent_minus_single"] = {
                "cases": len(shared),
                **paired_difference([a[c] for c in shared], [b[c] for c in shared]),
            }
    return out


def _cost(ran: list[dict[str, Any]], redrafts: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not ran:
        return None
    costs = [r["result"]["cost"] for r in ran]
    trip = mean(c["total_usd"] for c in costs)
    redraft = mean(r["result"]["cost"]["redraft_usd"] for r in redrafts) if redrafts else None
    research_calls = sum(1 for c in costs for call in c["calls"] if call["agent"] == "research")
    tokens = [
        sum(call["input_tokens"] + call["output_tokens"] for call in c["calls"]) for c in costs
    ]
    per_request = trip + (redraft or 0)
    return {
        "trip_usd": trip,
        "research_usd": mean(c["research_usd"] for c in costs),
        "planner_usd": mean(c["planner_usd"] for c in costs),
        "redraft_usd": redraft,
        "tokens_per_trip": mean(tokens),
        "research_model_calls": research_calls,
        # A "request" here is one trip plus one redraft (when redrafts ran).
        "per_day_at_10k_usd": per_request * REQUESTS_PER_DAY,
        "per_30_days_at_10k_usd": per_request * REQUESTS_PER_DAY * 30,
    }


def _fmt_rate(v: dict[str, Any]) -> str:
    lo, hi = v["ci95"]
    return f"{v['value']:.2f} [{lo:.2f}, {hi:.2f}]"


def to_markdown(summary: dict[str, Any], config: dict[str, Any]) -> str:
    lines = [
        f"# Eval run {config['label']}",
        "",
        f"{config['started_at']} · commit `{config['commit']}` · planner `{config['planner_model']}` "
        f"({config['planner_llm']}) · {config['trials']} trials · cases: {', '.join(config['cases'])}",
        "",
    ]
    if config.get("filled"):
        lines += ["Filled in (the cases leave these open): " + "; ".join(config["filled"]), ""]
    if config.get("stopped_early"):
        lines += [f"**Stopped early:** {config['stopped_early']}", ""]
    lines += [
        "## Pass rates (a run passes when every rule check that applies passes)",
        "",
        "| Mode | Cases | Runs | pass@1 [95% CI] | pass@k [95% CI] | pass^k [95% CI] |",
        "|---|---|---|---|---|---|",
    ]
    for mode, m in summary["modes"].items():
        k = m["k"]
        lines.append(
            f"| {mode} | {m['cases']} | {m['runs']} | {_fmt_rate(m['pass@1'])} | "
            f"k={k}: {_fmt_rate(m[f'pass@{k}'])} | k={k}: {_fmt_rate(m[f'pass^{k}'])} |"
        )
    if diff := summary.get("two_agent_minus_single"):
        lines += [
            "",
            f"Two-agent minus single-agent pass@1, over {diff['cases']} shared cases: "
            f"{diff['difference']:+.2f} [{diff['low']:+.2f}, {diff['high']:+.2f}] (paired, cases resampled).",
        ]
    names = sorted({n for m in summary["modes"].values() for n in m["checks"]})
    lines += ["", "## Checks", "", "| Check | " + " | ".join(summary["modes"]) + " |"]
    lines.append("|---|" + "---|" * len(summary["modes"]))
    for n in names:
        cells = []
        for m in summary["modes"].values():
            r = m["checks"].get(n)
            cells.append("n/a" if r is None else f"{r['rate']:.2f} (n={r['n']})")
        lines.append(f"| {n} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Per case (pass per trial)",
        "",
        "| Case | " + " | ".join(summary["modes"]) + " |",
        "|---|" + "---|" * len(summary["modes"]),
    ]
    for case in config["cases"]:
        cells = [
            " ".join("✓" if p else "✗" for p in m["per_case"].get(case, [])) or "-"
            for m in summary["modes"].values()
        ]
        lines.append(f"| {case} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Cost (mean per run, USD)",
        "",
        "| Mode | Trip | Research | Planner | Redraft | Tokens/trip | At 10k requests/day | Per 30 days |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for mode, m in summary["modes"].items():
        c = m["cost"]
        if c is None:
            continue
        redraft = "-" if c["redraft_usd"] is None else f"{c['redraft_usd']:.4f}"
        lines.append(
            f"| {mode} | {c['trip_usd']:.4f} | {c['research_usd']:.4f} | {c['planner_usd']:.4f} | "
            f"{redraft} | {c['tokens_per_trip']:,.0f} | {c['per_day_at_10k_usd']:,.0f} | "
            f"{c['per_30_days_at_10k_usd']:,.0f} |"
        )
    if any(m["cost"] and m["cost"]["research_model_calls"] == 0 for m in summary["modes"].values()):
        lines += [
            "",
            "Research made no uncached model calls in some mode, so its share above is $0. "
            "Cached calls are free, so this projection is a lower bound for research.",
        ]
    lines += [
        "",
        "The checks are rules, not Kyle's judgment. Read the failed runs in `runs/` before "
        "trusting these numbers.",
    ]
    return "\n".join(lines) + "\n"


# ---- running --------------------------------------------------------------------


def run_one(
    case: dict[str, Any], body: dict[str, Any], mode: str, trial: int, redraft: bool
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        result = cli.run_case(body, mode, redraft=redraft)
    except Exception as exc:  # a crash is a failed run, recorded, not the end of the eval
        result = {"error": f"{type(exc).__name__}: {exc}"}
    checks = grade(case, result)
    redraft_checks = grade_redraft(case, result)
    return {
        "case": case["id"],
        "mode": mode,
        "trial": trial,
        "seconds": round(time.monotonic() - started, 1),
        "checks": checks,
        "passed": passed(checks),
        "redraft_checks": redraft_checks,
        "redraft_passed": passed(redraft_checks) if redraft_checks else None,
        "result": result,
    }


def run_cost(run: dict[str, Any]) -> float:
    cost = run["result"].get("cost") or {}
    return float(cost.get("total_usd") or 0) + float(cost.get("redraft_usd") or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--cases", default="all", help="comma-separated case ids, or all")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--modes", default=",".join(MODES))
    parser.add_argument("--redraft", action="store_true", help="also grade the walkthrough redraft")
    parser.add_argument("--origin", default="DEN", help="for cases with no origin (flights)")
    parser.add_argument(
        "--drive-origin", default="Denver, CO", help="for drive cases with no origin"
    )
    parser.add_argument("--start-date", default="2027-03-10", help="for cases with no start date")
    parser.add_argument("--max-cost-usd", type=float, default=10.0)
    parser.add_argument("--label", default="manual")
    parser.add_argument("--out", type=Path, help="default: evals/results/<date>-<label>")
    args = parser.parse_args(argv)

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    if not modes or any(m not in MODES for m in modes) or args.trials < 1:
        print(f"error: --modes must be from {MODES} and --trials at least 1", file=sys.stderr)
        return 2
    try:
        cases = load_cases(None if args.cases == "all" else args.cases.split(","))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    started = datetime.now(UTC)
    out = args.out or RESULTS_DIR / f"{started:%Y-%m-%d}-{args.label}"
    (out / "runs").mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    config: dict[str, Any] = {
        "label": args.label,
        "started_at": started.isoformat(timespec="seconds"),
        "commit": os.environ.get("GITHUB_SHA", "local")[:12],
        "planner_llm": settings.planner_llm,
        "planner_model": settings.planner_model,
        "trials": args.trials,
        "modes": modes,
        "redraft": args.redraft,
        "max_cost_usd": args.max_cost_usd,
        "cases": [c["id"] for c in cases],
        "filled": [],
        "stopped_early": None,
    }
    bodies = {}
    for case in cases:
        body, filled = fill_input(
            case, origin=args.origin, drive_origin=args.drive_origin, start_date=args.start_date
        )
        bodies[case["id"]] = body
        if filled:
            config["filled"].append(f"{case['id']}: {', '.join(filled)}")

    runs: list[dict[str, Any]] = []
    spent = 0.0
    # Trials outermost: if the budget runs out, every case still has the same number of trials.
    for trial in range(1, args.trials + 1):
        for case in cases:
            for mode in modes:
                if spent >= args.max_cost_usd:
                    config["stopped_early"] = (
                        f"spent ${spent:.2f} of the ${args.max_cost_usd:.2f} budget "
                        f"before trial {trial} of {case['id']} ({mode})"
                    )
                    break
                run = run_one(case, bodies[case["id"]], mode, trial, args.redraft)
                spent += run_cost(run)
                runs.append(run)
                name = f"{case['id']}__{mode}__t{trial}.json"
                (out / "runs" / name).write_text(
                    json.dumps(run, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
                )
                print(
                    f"{case['id']} {mode} t{trial}: {'pass' if run['passed'] else 'FAIL'} "
                    f"(${run_cost(run):.4f}, {run['seconds']}s, total ${spent:.2f})",
                    flush=True,
                )
            if config["stopped_early"]:
                break
        if config["stopped_early"]:
            break

    if not runs:
        print("error: no runs (is --max-cost-usd above 0?)", file=sys.stderr)
        return 2
    config["spent_usd"] = spent
    summary = summarize(runs, [c["id"] for c in cases])
    (out / "summary.json").write_text(
        json.dumps({"config": config, **summary}, indent=2, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(to_markdown(summary, config), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
