# Sample research outputs

Ready-made output of the research agent for the 13 cases in `../tests/test_cases.json`. **Use these to build against the
agent without running it**: no API keys, no `claude` CLI, no network, no database.

Written for: Jake (backend, planner), Fernando (frontend), and any coding agent working in those areas.
Owner of this folder and of the agent: Kyle. If you need a different shape, propose it (see "Asking for changes").

## Read this first: the data is synthetic

- **Flights and lodging are generated**, not real. Ids contain `synthetic`, carriers are "Synthetic Air A-D", hotels are
  "Synthetic Hotel NNNN", links point to `synthetic.invalid`, and every flight and hotel price is `price_type: "estimate"`
  with `confidence.level: "low"` and an `estimate_method` that says "Synthetic test data".
- **Everything else is a replay of real data collected earlier**: activities (Wikivoyage, OpenStreetMap via Geoapify),
  advisories (State Department), ground transport (Geoapify routing plus our estimates). Their `retrieved_at` is the time
  the file was generated, but the content was fetched on or before 2026-11-22.
- **Never show these in the demo as real prices** and never use them for a claim about price accuracy. The demo and live
  runs use recorded sandbox data instead (see `../README.md`, "Running it").
- `feasibility.reasoning` describes the prices honestly: for these files it says the flight and lodging prices are
  SYNTHETIC test data. (An earlier version said "live prices"; fixed in `research/agent.py` `_price_basis_phrase`.)

## Files

| File | What it is |
|---|---|
| `<case-id>.json` | One full research output. Same shape as a real run, minus keys that start with `_`. |
| `index.json` | One row per case: `status`, `verdict`, `estimated_minimum_total`, counts of flights, lodging, activities and gaps. Read this to pick a case. |

Cases and what each is good for:

| Case id | Status | Verdict | Use it to test |
|---|---|---|---|
| `tokyo-5d-5000` | ok | comfortable | The normal path. Flights, lodging, 90+ activities, advisory. Start here. |
| `cos-daytrip-500` | ok | comfortable | A 1-day trip: no flights, no lodging (empty lists, not an error). |
| `europe-2w-10000` | ok | tight | Multi-city trip, several stops. |
| `japan-month-500-impossible` | infeasible | likely_impossible | **Honest "not possible"** screen (product rule 3). Show the minimum cost. |
| `ukraine-3d-1000-hard` | ok | very_tight | A risky destination: advisory `do_not_travel` (rule 4: warn, then let the user decide). The trip still has flights and plans. |
| `solo-budget-cheap-regional` | ok | comfortable | A cheap trip. |
| `tight-budget-borderline` | ok | very_tight | A budget right at the limit. |
| `group-of-four` | ok | very_tight | More than 2 travelers: lodging is priced per room, flights for the whole party. |
| `ambiguous-destination` | ok | tight | A destination the agent had to interpret; the assumption is in `notes`. |
| `non-usd-budget` | ok | comfortable | A GBP budget; prices in other currencies carry `amount_normalized` (in GBP) and `fx_rate`. |
| `invalid-past-date` | error | unknown | A rejected request. Show the error state. |
| `invalid-zero-budget` | error | unknown | A rejected request. |
| `remote-sparse-data` | error | unknown | Tristan da Cunha: the geocoder has no result for the island's only settlement, so the agent stops with a `gap` and no plan (it does not invent coordinates). `notes` still carry what the agent learned (ship-only access, about 6 days from Cape Town). Show this as an honest dead end. |

`index.json` is the source of truth for the verdicts; the table above was written from it on 2026-11-29 and can drift if
the files are regenerated after an agent change.

## Shape (top level)

```
request_id, status ("ok" | "partial" | "infeasible" | "error"), generated_at, currency
advisories[]        level (normal | caution | reconsider | do_not_travel), region, summary, source_url, retrieved_at
                    regions[] = areas inside the country the advisory singles out: level, area, reason, mentions_destination
flights[]           segments[], stops, duration_minutes, price {...}, source {...}, confidence {...}
lodging[]           name, area, location, distance_to_center_km, check_in/out, rating, price (per night), total_stay_price, source, confidence
activities[]        name, category, description, location, distance_to_center_km, price, duration_minutes, source, confidence
ground_transport[]  mode, from, to, distance_km, duration_minutes, price, source, confidence
feasibility         budget, estimated_minimum_total, verdict, reasoning, breakdown {...}
gaps[]              category, reason, source_attempted      <- things NOT found. Never assume they exist.
notes[]             assumptions made, shown to the user where it matters
```

The full definition is `../schema/research_output.schema.json`. Every file here validates against it.

### Locations and distances

Every activity and lodging item has `location` `{lat, lng}`, and `distance_to_center_km`: straight-line km to the centre of
its stop, rounded up. It is for grouping places by area, **not a travel distance** (roads are about 1.2 to 2 times
longer, more for short hops). For real distances between specific places use `research.distances.matrix_for_items` (see `../README.md`,
"Distances between places"); it needs the Geoapify key to get road distances and otherwise returns a labelled estimate.
In these sample files the median Tokyo activity is about 1.9 km from the centre and the farthest about 78 km (day trips).
Do not use these samples to test road routing: the cache has no matrix responses. (Field added 2026-11-29.)

### Price rules that matter when you consume this

Every price object has `amount`, `currency`, `basis`, `price_type`, `retrieved_at` and `price_layer`.

- **`basis` differs by category. Do not add prices without converting.**
  - flights: `total_all_travelers` (already the whole party)
  - lodging: `per_night` per room (`total_stay_price` is per room for the stay; >2 travelers need `ceil(n/2)` rooms)
  - activities: `per_person`
  - ground transport: `per_group`
- `price_type` is `live_quote`, `published_rate` or `estimate`. Estimates are rounded up on purpose (product rule 1).
  Show them as estimates.
- `advisories[].regions` can be empty (most countries) and can be stricter than the country `level`. Warn on the
  strictest level you show, then let the user proceed. Show `area` text, never only `mentions_destination`.
  None of the sample cases currently has a region that names its destination; the shape is exercised by
  `tests/test_advisory_regions.py`. (Added 2026-11-29; the field is new, so tell Jake and Fernando.)
- Every item has a `source.url`, and a price has `retrieved_at`. The UI must show both (product rule 2).
- Other currencies: `amount_normalized` and `fx_rate` are present and `amount_normalized` is in the request currency.
- These fields do **not** match `docs/api-contract.md` yet (`price.amount` here, `price` there; `source.url` here,
  `source_url` there; `retrieved_at` here, `fetched_at` there). Mapping is the backend's job and is still open
  (`../TODO.md`, "Match the contract"). Do not rename fields in these files by hand.

## Regenerating

```bash
cd researchAgent
python3 scripts/make_sample_outputs.py                        # all 13 cases, about 15 seconds
python3 scripts/make_sample_outputs.py tokyo-5d-5000          # one case
python3 scripts/make_sample_outputs.py --out /tmp/somewhere   # elsewhere, leaves this folder alone
```

- Fully offline and free. It forces `TRAVAI_SANDBOX_DATA=synthetic`, removes `TRAVAI_ALLOW_NETWORK`, and replays from
  `tests/fixtures/`. A case the cache cannot answer is printed as SKIPPED, never faked.
- **Prices are deterministic**: the same request always gives the same synthetic fare. `generated_at` and `retrieved_at`
  timestamps change on every run, so expect a noisy diff in git. Only regenerate when the agent or schema changes.
- To add a case, add it to `tests/test_cases.json` (and replay data to `tests/fixtures/` if its places are new), then run
  the script. Eval cases in `../../evals/cases/` are separate.

## Asking for changes

Do not edit these files or `research/` from another area. Open a PR description or a note in `docs/api-contract.md`
saying what you need (new case, new field, different shape) and tag Kyle. Contract changes go in the same PR as the code
that needs them (see the root `CLAUDE.md`).
