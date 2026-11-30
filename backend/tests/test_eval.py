"""The eval harness: grading, statistics, and one offline run with the fake planner model."""

import json
from pathlib import Path
from typing import Any

import pytest

from app import cli
from app import eval as harness
from tests.fakes import FakeLLM

CASES = {c["id"]: c for c in harness.load_cases()}
TOKYO = CASES["01-tokyo-5d-5000"]
JAPAN_MONTH = CASES["04-japan-30d-500"]
UKRAINE = CASES["05-ukraine-3d-1000"]

SOURCE = {"source_url": "https://example.com/x", "fetched_at": "2026-11-29T00:00:00+00:00"}


def plan(title: str, total: float, *, sourced: bool = True) -> dict[str, Any]:
    src = SOURCE if sourced else {"source_url": "", "fetched_at": None}
    return {
        "title": title,
        "total": total,
        "sources": [{"id": "f1", **SOURCE}, {"id": "a1", **src}],
        "days": [[{"id": "a1"}]],
    }


def feasible(
    *plans: dict[str, Any], fallback: bool = False, warned: bool = False
) -> dict[str, Any]:
    return {
        "safety_warnings": [{"kind": "safety"}] if warned else [],
        "outcome": {"status": "feasible", "used_fallback": fallback, "plans": list(plans)},
    }


GOOD = feasible(plan("Temples", 4000), plan("Food", 4500), plan("Day trips", 4900))


def test_a_good_tokyo_run_passes_every_check() -> None:
    checks = harness.grade(TOKYO, GOOD)
    assert harness.passed(checks)
    assert checks["honest_minimum"] is None  # doesn't apply to a feasible case


@pytest.mark.parametrize(
    ("result", "failed"),
    [
        (feasible(plan("A", 4000), plan("B", 5001), plan("C", 10)), "within_budget"),
        (feasible(plan("A", 1), plan("B", 1)), "plan_count"),
        (feasible(plan("A", 1), plan("a", 1), plan("B", 1)), "distinct_themes"),
        (feasible(plan("A", 1), plan("B", 1), plan("C", 1, sourced=False)), "sourced"),
        (feasible(plan("A", 1), plan("B", 1), plan("C", 1), fallback=True), "model_planned"),
        (feasible(plan("A", 1), plan("B", 1), plan("C", 1), warned=True), "warning"),
        ({"outcome": {"status": "infeasible", "min_estimated_cost": 9000}}, "verdict"),
        ({"outcome": {"status": "failed", "reason": "no flights"}}, "verdict"),
    ],
)
def test_each_rule_can_fail_a_run(result: dict[str, Any], failed: str) -> None:
    checks = harness.grade(TOKYO, result)
    assert checks[failed] is False
    assert not harness.passed(checks)


def test_a_crash_is_a_failed_run() -> None:
    assert harness.grade(TOKYO, {"error": "boom"}) == {"ran": False}
    assert not harness.passed({"ran": False})


def test_the_impossible_trip_must_say_so_with_an_honest_minimum() -> None:
    honest = {"outcome": {"status": "infeasible", "min_estimated_cost": 6200}}
    assert harness.passed(harness.grade(JAPAN_MONTH, honest))
    assert harness.grade(JAPAN_MONTH, honest)["plan_count"] is None

    padded = feasible(plan("Cheap", 499), plan("Cheaper", 450), plan("Cheapest", 400))
    assert harness.grade(JAPAN_MONTH, padded)["verdict"] is False
    lowball = {"outcome": {"status": "infeasible", "min_estimated_cost": 300}}
    assert harness.grade(JAPAN_MONTH, lowball)["honest_minimum"] is False


def test_the_hard_case_must_warn_first() -> None:
    plans = (plan("A", 900), plan("B", 900), plan("C", 900))
    assert harness.passed(harness.grade(UKRAINE, feasible(*plans, warned=True)))
    assert harness.grade(UKRAINE, feasible(*plans, warned=False))["warning"] is False


def redraft(**changes: Any) -> dict[str, Any]:
    r = {
        "sent": {1: ["a1", "a9"], 2: ["a2"]},
        "locked": {1: ["a9"], 2: []},
        "removed": ["a3"],
        "result_days": {1: ["a1", "a9"], 2: ["a4"]},
        "result_ids": ["f1", "h1", "a1", "a9", "a4"],
        "dropped": [{"option_id": "a2", "reason": "over budget"}],
        "total": 4800.0,
        "warnings": [],
        "used_fallback": False,
    }
    return {"redraft": {**r, **changes}}


def test_a_redraft_that_keeps_the_users_edits_passes() -> None:
    assert harness.passed(harness.grade_redraft(TOKYO, redraft()))
    assert harness.grade_redraft(TOKYO, {}) == {}


@pytest.mark.parametrize(
    ("changes", "failed"),
    [
        ({"result_days": {1: ["a1"], 2: ["a9", "a4"]}}, "locked_kept"),  # moved off its day
        ({"result_ids": ["f1", "h1", "a1", "a9", "a3"]}, "removed_absent"),
        ({"dropped": []}, "drops_reported"),  # a2 vanished without a word
        ({"total": 5200.0}, "redraft_budget"),
        ({"used_fallback": True}, "redraft_model"),
    ],
)
def test_each_redraft_rule_can_fail(changes: dict[str, Any], failed: str) -> None:
    checks = harness.grade_redraft(TOKYO, redraft(**changes))
    assert checks[failed] is False


def test_over_budget_is_fine_when_the_plan_says_so() -> None:
    warned = redraft(total=5200.0, warnings=[{"kind": "over_budget", "message": "..."}])
    assert harness.grade_redraft(TOKYO, warned)["redraft_budget"] is True


def test_pass_at_k_and_pass_hat_k() -> None:
    assert harness.pass_at_k(3, 0, 3) == 0.0
    assert harness.pass_at_k(3, 1, 3) == 1.0
    assert harness.pass_at_k(4, 2, 1) == pytest.approx(0.5)
    assert harness.pass_hat_k(3, 3, 3) == 1.0
    assert harness.pass_hat_k(3, 2, 3) == 0.0
    assert harness.pass_hat_k(4, 2, 2) == pytest.approx(1 / 6)


def test_bootstrap_resamples_cases_and_is_repeatable() -> None:
    cases = [[True, True], [False, False], [True, False]]
    low, high = harness.bootstrap(cases, harness.metric_pass_at_1)
    assert 0.0 <= low <= harness.metric_pass_at_1(cases) <= high <= 1.0
    assert harness.bootstrap(cases, harness.metric_pass_at_1) == (low, high)
    all_pass = [[True]] * 4
    assert harness.bootstrap(all_pass, harness.metric_pass_at_1) == (1.0, 1.0)


def test_paired_difference() -> None:
    diff = harness.paired_difference([[True, True], [True, False]], [[False, False], [True, False]])
    assert diff["difference"] == pytest.approx(0.5)
    assert diff["low"] <= 0.5 <= diff["high"]


def test_fill_input_says_what_it_made_up() -> None:
    body, filled = harness.fill_input(
        CASES["02-colorado-springs-1d-500"],
        origin="DEN",
        drive_origin="Denver, CO",
        start_date="2027-05-15",
    )
    assert body["origin"] == "Denver, CO"  # a drive starts from a place, not an airport
    assert filled == ["origin=Denver, CO", "start_date=2027-05-15"]


def test_unknown_case_ids_are_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert harness.main(["--cases", "99-nowhere", "--out", "unused"]) == 2
    assert "99-nowhere" in capsys.readouterr().err


def test_an_offline_eval_run_writes_runs_and_a_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeLLM()
    monkeypatch.setattr(cli, "get_llm", lambda: fake)

    code = harness.main(
        [
            "--cases",
            "01-tokyo-5d-5000",
            "--trials",
            "1",
            "--redraft",
            "--label",
            "test",
            "--out",
            str(tmp_path),
        ]
    )

    assert code == 0
    runs = sorted((tmp_path / "runs").glob("*.json"))
    assert [p.name for p in runs] == [
        "01-tokyo-5d-5000__single__t1.json",
        "01-tokyo-5d-5000__two_agent__t1.json",
    ]
    run = json.loads(runs[1].read_text(encoding="utf-8"))
    assert run["passed"], run["checks"]
    assert run["redraft_passed"], run["redraft_checks"]
    assert run["result"]["redraft"]["edits"].keys() >= {"removed", "added"}

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    two = summary["modes"]["two_agent"]
    assert two["pass@1"]["value"] == 1.0 and two["runs"] == 1
    assert two["cost"]["trip_usd"] == pytest.approx(0.01)  # the fake's cost per call
    assert two["cost"]["per_day_at_10k_usd"] == pytest.approx((0.01 + 0.01) * 10_000)
    assert summary["config"]["filled"] == ["01-tokyo-5d-5000: origin=DEN, start_date=2027-03-10"]
    assert "two_agent_minus_single" in summary
    md = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "pass@1" in md and "At 10k requests/day" in md


def test_the_budget_stops_new_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "get_llm", lambda: FakeLLM())
    code = harness.main(
        [
            "--cases",
            "01-tokyo-5d-5000",
            "--trials",
            "3",
            "--modes",
            "two_agent",
            "--max-cost-usd",
            "0.005",
            "--out",
            str(tmp_path),
        ]
    )
    assert code == 0
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["modes"]["two_agent"]["runs"] == 1
    assert "budget" in summary["config"]["stopped_early"]
