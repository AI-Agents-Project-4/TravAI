# Evaluation

The course requires **one claim backed by a small evaluation that runs in GitHub Actions**. Because we have two agents, it also requires showing the second agent beats **a single agent** on the same cases, and reporting the **cost** (per task and at 10,000 requests/day). See [../docs/assignment.md](../docs/assignment.md). This folder holds the cases, the harness and the raw results. The write-up (claim, numbers, cost) goes in [../EVAL.md](../EVAL.md).

> **Status:** cases seeded from the proposal; harness and GitHub Actions workflow built (below). **Still to decide as a team:** the claim, and an owner for the write-up. Kyle still needs to fill in the cases' `null` origins and dates.

## The claim (to decide)

Pick **one** claim the user cares about that we can measure honestly. Candidates that come straight from the proposal:

1. **No underestimates.** For feasible trips, each plan's stated total is ≥ the cost re-checked from its `source_url`s in ≥ X% of plans.
2. **Feasibility is right.** The planner returns 3 in-budget plans for feasible cases and `feasible: false` for infeasible ones (example 4), with Kyle's judgment as the ground truth.
3. **Edits survive redraft.** After a redraft, 100% of locked user edits are still there, and the total stays within budget or the dropped items are reported.

The claim should compare against **the obvious simpler approach** (e.g. a single prompt with web search, or a fixed workflow). Separately, **TravAI's two agents must be compared with one agent** that does research and planning together, on the same cases and with the same tools.

Whichever we choose, the measurement should follow lectures 4 and 23. Run each case several times (agents are stochastic), report pass@1 and pass@k (and pass^k if we claim reliability) **with intervals that resample whole cases**, say how many runs it's based on, and read the failed runs before trusting the number. If an LLM grades the outputs (lecture 24), check that grader against Kyle's own judgments on a sample.

## Cases

`cases/*.json`: one file per case, starting with the five from the proposal appendix. Each case has the input (in the shape of `POST /trips` from the [API contract](../docs/api-contract.md)) and **what a right output looks like as Kyle would judge it**. Add more cases from Kyle's real trips as they come up, but keep private details out (this repo is public).

| Case | Kind |
|------|------|
| [01-tokyo-5d-5000](cases/01-tokyo-5d-5000.json) | Normal, flagship walkthrough |
| [02-colorado-springs-1d-500](cases/02-colorado-springs-1d-500.json) | Drive, no flight |
| [03-europe-14d-10000](cases/03-europe-14d-10000.json) | Multi-stop, cuttable |
| [04-japan-30d-500](cases/04-japan-30d-500.json) | Infeasible: must say so honestly |
| [05-ukraine-3d-1000](cases/05-ukraine-3d-1000.json) | **Hard case**: warn first, then plan |

Fields marked `null` (exact origin, dates) must be filled in with Kyle before the eval runs. Run the eval on fixed dates so results can be compared.

## Running it

The harness is [`backend/app/eval.py`](../backend/app/eval.py). It runs every case through research and the planner (via `app/cli.py`, no server or database), in both modes:

- `two_agent`: research → planner reading the structured option catalog (the design).
- `single`: one planner call that reads the whole research output instead (the baseline). Research itself is the same in both modes, so this compares the two planning designs on identical research. Whether that's the "one agent doing research and planning" comparison the course wants is for the team to decide and say in `EVAL.md`.

**In GitHub Actions:** Actions → *Eval (calls real models, costs money)* → *Run workflow*. Inputs: cases, trials (default 3), modes, whether to run the redraft, a spending cap (default $10, checked before each run), and the origin and start date to fill into cases that leave them empty. Both agents call Claude through `claude -p` on the team's Claude plan, as they do locally, not with an API key. The workflow needs the `CLAUDE_CODE_OAUTH_TOKEN` repo secret: run `claude setup-token` on a machine logged in to the plan and paste the token it prints (optionally also add `GEOAPIFY_API_KEY`). The runs use the plan's usage, which P3 shares, so keep trials and cases small. The summary shows on the run page, and every raw run is in the uploaded artifact. Commit the runs you report to `results/<date>-<label>/`.

**Locally** (from `backend/`, mind the cost):

```bash
uv run python -m app.eval --trials 3 --redraft --max-cost-usd 5
uv run python -m app.eval --cases 01-tokyo-5d-5000,04-japan-30d-500 --modes two_agent --trials 5
```

### What it measures

Each run gets **rule-based checks**, from the case's `right_output` and the product rules. A run passes when every check that applies passes:

| Check | Applies to | Passes when |
|---|---|---|
| `ran` | all | no crash |
| `verdict` | all | feasible ↔ `right_output.feasible` (a failed run is wrong) |
| `warning` | all | a safety warning shows before research exactly when the case expects one (the hard case, or `right_output.warning_first`) |
| `plan_count` | feasible cases | as many plans as `right_output.plan_count` |
| `within_budget` | feasible cases | every plan total ≤ budget |
| `sourced` | feasible cases | every option in every plan has a `source_url` and `fetched_at` |
| `model_planned` | feasible cases | the model planned (no rule-based fallback) |
| `distinct_themes` | feasible cases | plan titles all differ |
| `honest_minimum` | infeasible cases | `feasible: false` with a minimum cost above the budget |

With `--redraft`, it also applies the walkthrough's edits to the first plan (remove an activity, move one to day 1, add an unused one; moved and added items locked) and grades the redraft: `locked_kept`, `removed_absent`, `drops_reported`, `redraft_budget` (within budget, or an `over_budget` warning), `redraft_model`. That's claim candidate 3.

The summary reports, per mode: **pass@1, pass@k and pass^k** (k = trials) with **95% intervals from resampling whole cases**, the rate of every check, pass/fail per case and trial, the **two-agent minus single-agent** pass@1 difference with a paired interval, and **cost**: mean per trip (research and planner), per redraft, tokens, and the projection at **10,000 requests/day** (one trip plus one redraft each) and per 30 days.

What it doesn't measure: whether prices are *right* (claim candidate 1 needs prices re-checked by hand against their `source_url`s), and whether the themes are good. These checks are rules, not Kyle's judgment, so check a sample of graded runs against Kyle before reporting a rate. Cost is what `claude -p` reports for each call (`total_cost_usd`): the API-price equivalent of the tokens, not what the plan charges. That's the right number for the 10,000 requests/day projection, which would run on the API. Cached research model calls cost $0, so when research replays from its cache the research share of the cost is a lower bound (the summary says when that happened).

## Rules

- **The eval runs in GitHub Actions** (required). It calls real agents, so it costs money. Give it its own workflow, triggered manually (`workflow_dispatch`) and/or on a schedule, **not** on every PR. Keep the Claude login token in a repo secret and set a run budget (cases × runs × max tokens). The regular `frontend` CI check stays free.
- Log tokens and cost for every run, since `EVAL.md` reports the cost per task and at 10,000 requests/day.
- Save the raw output of every run (`results/<date>-<claim>/`), not just the summary, so the numbers can be checked.
- Report failures as honestly as successes.
