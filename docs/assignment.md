# The assignment (Project 4)

TravAI is the group project (P4) for *Coding with AI Agents* (CSCI 498E/598E, Colorado School of Mines, Fall 2026). It's 30% of the final grade. Team: Fernando, Jake, Kyle.

> **This is a summary, not the source.** Synced **2026-12-01**. When sources disagree, this order wins:
> 1. **Canvas** (system of record for deadlines, grades and assignment pages)
> 2. **Student repo** (private, enrolled students only): `Mines-Coding-with-AI-Agents/student`, especially `projects/p4-full-stack-agent/`, `SCHEDULE.md` and `ANNOUNCEMENTS.md`
> 3. **Course site** (public): <https://github.com/Mines-Coding-with-AI-Agents/course>
>
> A session-start hook warns when the watched course files change after this sync (see "Keeping this current" below). The student repo is private, so this file paraphrases it instead of copying it.

## What P4 requires

| Requirement | Where it lives in this repo | Status |
|-------------|-----------------------------|--------|
| A real product for a real user, with an agent at its core (with a justification for needing an agent) | `frontend/`, `backend/` | In progress |
| **One claim backed by a small evaluation that runs in GitHub Actions**, e.g. "beats the obvious simpler approach" | [../EVAL.md](../EVAL.md), [../evals/](../evals/) | Harness in PR #16; claim not chosen, not run |
| **Multi-agent justification:** because we use 2 agents, the eval must also show the second agent earns its place **against a single agent** | [../EVAL.md](../EVAL.md) | Single-agent mode in PR #16; not run |
| **Cost:** cost of one task, and projected cost at **10,000 requests/day** | [../EVAL.md](../EVAL.md) | Computed by the PR #16 harness; not run |
| **Threat model:** which legs of the lethal trifecta we have and what we did about each | [threat-model.md](threat-model.md) | Draft |
| **Public repo** with `README.md`, `DECISIONS.md` (judgment calls and why), `EVAL.md` (the claim and the numbers), and a **recorded demo** | repo root | Stubs |
| **Live presentation** Thu Dec 3 or Tue Dec 8: 8–12 min plus about 3 min of questions, slides uploaded to Canvas beforehand (see below) | — | Not started |
| **Demo video post** on Canvas by Tue Dec 8, 11:59 pm (see below) | Canvas, link in `README.md` | Not started |
| **AI-assisted review of the repo**, checked by the instructor | the whole repo | — |

### How the presentation is graded (Canvas, "Project 4 - Final presentation")

Graded in the room on four things, plus **whether each of us can explain our own part**:

1. **The system running live on a real task from our user.** Bring a **recorded backup** in case the live run fails.
2. **The claim and its evaluation:** what we measured, on which examples, and the number we got.
3. **The cost:** one task, and at 10,000 requests a day.
4. **The threat model:** which legs of the lethal trifecta we have, and what we did about each.

Each team gets **8–12 minutes, then about 3 minutes of questions**. One member uploads the slides (**one PDF or PPTX** for the team) to the Canvas assignment **before class on the day we present**.

### The demo video post (Canvas, "Project 4 - Final demonstration")

One member posts for the team by **Tue Dec 8, 11:59 pm**, so the whole class can see what each team built:

- The team name and its members
- What we built and who it's for, in two or three sentences. Describe the user by role unless they agreed to be named
- A **5–10 minute recorded demo** of the system doing a real task from start to finish, as an unlisted YouTube or Google Drive link

Replies to other teams' posts are welcome but not required.

No separate rubric for the repo has been released. When one comes out, sync this file.

## Rules that shape how we work

- **Each member owns one named part from the first week to the presentation**, and presents and answers questions on it. **The commit history shows who owned what**, so each person commits their own part (agent-assisted is fine; agents committing in a teammate's area is not).
- **The user's judgment is the ground truth.** The member who knows the domain leads the user conversations and the examples the eval checks. Our user is Kyle (proposal), and Kyle owns the examples.
- **The five proposal examples are the first eval cases** ([../evals/cases/](../evals/cases/)). #5 is the hard case.
- **Public repo privacy:** describe users by role unless they agree to be named, and keep private example details out.
- **Concrete and honest beats ambitious.** Naming a risk or a failure honestly never costs points.

> ⚠️ **Open question for the instructor:** the student-repo P4 README asks for a user *outside this class*. The Canvas proposal page says *in or outside your group*. Our user is a team member. Canvas wins per the course's own rule, but confirm this with the instructor.

## Dates

| Date | What |
|------|------|
| Fri Nov 6 | Proposal due ✅ |
| Tue Nov 24 (lecture 25) | **Optional dry run** of the presentation (P4 README; the schedule lists the lecture as "Open SOTA Discussion") |
| Thu Nov 26 | Thanksgiving, no class |
| Tue Dec 1 (lecture 26) | Security & Guardrails, input for the threat model |
| **Thu Dec 3 / Tue Dec 8** | **Presentations, live.** Slides (PDF or PPTX) uploaded to Canvas before class that day, and a recorded backup of the demo ready. Which day we present: *to confirm* |
| **Tue Dec 8, 11:59 pm** | **Demo video post on Canvas** (5–10 min). P4 due |
| Wed Dec 9 | P3 (individual) due, moved from Nov 24. Firm, no late days. It uses the same Claude plan as our P4 work, and the instructor suggests finishing P3's long runs by about Dec 1. Plan P4 usage around it |

## Lectures that feed into the project

| Lecture | Date | Relevant to |
|---------|------|-------------|
| 18 Agent Architectures | Oct 29 | Workflow vs. agent, measured. Our "why an agent" argument |
| 19 Multi-Agent Systems | Nov 3 | One agent vs. a lead + worker, measured. Our "why two agents" eval |
| 20–21 Build From Scratch, Agent SDK | Nov 5, Nov 10 | Building the research and planner agents, bounding their spend |
| 22 Reading Benchmarks Critically | Nov 12 | Choosing a claim that measures what we think it does |
| 23 Evals Are Experiments | Nov 17 | Eval harness: several trials per case, pass@1 / pass@k / pass^k, intervals that resample whole cases, and reading the failed trials before trusting the number |
| 24 LLM as Judge | Nov 19 | Grading plans automatically, and checking the grader |
| 26 Security and Guardrails | Dec 1 | Threat model: lethal trifecta, indirect prompt injection |

Earlier ones that apply: **4** (no single run proves anything), **10** (tool design and reliability), **11** (a schema guarantees shape, not truth), **P2** (an eval that runs in GitHub Actions).

## Keeping this current

- `.claude/hooks/course-check.sh` runs when a Claude Code session starts. It compares the watched course files listed in `.claude/course-snapshot.tsv` with GitHub, and lists current P4 announcements. It says nothing when nothing changed, and it skips silently if `gh` isn't logged in or you're offline.
- When it reports a change, run `/course-sync` to re-read the sources, update this file and the snapshot, and open a PR.
- Canvas isn't covered. When something new about P4 is posted on Canvas, paste it in and run `/course-sync`. *Canvas content last added: 2026-12-01 (final presentation and final demonstration pages).*
