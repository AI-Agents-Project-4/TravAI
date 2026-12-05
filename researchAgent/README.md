# TravAI research agent

The research agent takes a trip request and returns the research the planner agent needs: flights, hotels, activities,
ground transport, travel advisories, a budget feasibility verdict, and an explicit list of things it could not find.
Every price comes with a source link and a retrieval time. The agent never fills a hole with an invented number. It
either marks a value as an `estimate` with the method used, or reports a `gap`.

The output shape is defined in `schema/research_output.schema.json`, and every run is validated against it.

## Setup

Run everything from the `researchAgent/` directory.

1. **Python 3.9+** and `pip install -r requirements.txt` (`jsonschema`, `pytest`; everything else is standard library).
2. **Claude Code** (`claude`) installed and logged in. The judgment steps run `claude -p`, so no Anthropic API key is needed. A sandbox demo still needs it: the model's reasoning steps (tools off, no web) run live.
3. `cp .env.example .env` and fill in the keys you need:

| Key | Needed for | Not needed when |
|---|---|---|
| `GEOAPIFY_API_KEY` | live map lookups (places, geocoding, routing): the only live data in a demo | everything you need is already cached |
| `IGNAV_API_KEY` | flights, only to record new data (`--gather`) | the default sandbox, `--offline` |
| `SERP_API_KEY` | hotels, only to record new data (`--gather`) | the default sandbox, `--offline` |

A missing key raises an error that names the key, and that run fails. Never commit `.env`.

## Running it

**The default is the sandbox, and a demo or live run must use it.** Flights and hotels come from recorded real data, everything else from the cache, and only two things may run live: Geoapify, and `claude -p` with tools off (reasoning only, no web access). Collecting new data is a separate, explicit act (`--gather`).

| Mode | How to select | Flights and hotels | Everything else | Use it for |
|---|---|---|---|---|
| **sandbox** (default) | nothing | recorded data, nearest match if the trip was not recorded (see [Sandbox mode](#sandbox-mode-recorded-flights-and-hotels)) | exact-request cache only. **Live:** Geoapify, and `claude -p` with tools off. Web price search never runs (those places get the category estimate) | demos, live runs, development, CI |
| **offline replay** | `--offline` | same | exact-request cache only, Geoapify and `claude` included: no network at all | reproducing a past run |
| **gather** | `--gather` (sets `TRAVAI_ALLOW_NETWORK=1`) | Ignav and SerpApi, cache-first (add `--sandbox` to keep using recordings) | cache-first: live on a miss, including web search | recording new data. Spends API quota |

```bash
python3 scripts/run_agent.py tokyo-5d-5000               # sandbox (default)
python3 scripts/run_agent.py tokyo-5d-5000 --offline     # no network at all, Geoapify included
python3 scripts/run_agent.py tokyo-5d-5000 --gather      # ONLY to collect new data: reaches the network, spends quota
python3 tests/run_cases.py [ids...] [--gather]           # all cases + automated checks -> tests/outputs/report.md
python3 -m pytest tests -q                               # unit tests (no network, no keys)
```

The backend and the demo must never set `TRAVAI_ALLOW_NETWORK`. It is enforced in three places: `core._fetch` (all HTTP; the guard's own host list shrinks to Geoapify), `core.claude_json`, and the socket code in `fetch_guard`. A cache miss on a cache-only host raises `CacheMiss` like `--offline`. A request nothing can cover (no recorded fares, a trip whose steps are not cached and cannot run) returns a gap or `status: "error"`, not an exception. `_usage.network` says `"sandbox"` or `"live"`, and live Geoapify and model calls are counted in `_usage`.

### Does a run call the real APIs?

In the sandbox (the default): **Geoapify** and **`claude -p` with tools off** can run for real on a cache miss; nothing else can. In `--gather` mode every external call (Ignav, SerpApi, Geoapify, Wikivoyage, State Dept, FX, each `claude -p` step) checks the on-disk cache first (`tests/fixtures/`) and goes live only on a miss.

- **Cache hit:** no network call and no `claude` call. Rerunning a case you have already run makes zero calls and costs nothing.
- **The key is the exact request.** A different date, party size, destination or currency is a different request, so it is a miss. Flights and hotels are the exception in the sandbox: they use the nearest recording instead.
- **Cached results never expire by default.** `cache_ttl_hours=None` keeps them forever, so prices keep their original `retrieved_at`. Cache-only hosts ignore the TTL. To refresh, gather again, or delete the cache files for that request.
- **`--offline` is the strict version:** a miss raises `CacheMiss` instead of calling anything.

`run_agent.py` takes a case id (not a free-form trip; run it with no arguments to list the ids) and writes `tests/outputs/<id>.json`. That folder is generated and
gitignored. For your own trip, call `run()` from Python:

```python
from research.agent import run

output = run({
    "origin": "DEN", "destinations": ["Tokyo, Japan"], "start_date": "2027-03-10", "duration_days": 5,
    "travelers": 1, "budget": 5000, "currency": "USD", "transport_modes": ["flight"],
    # optional: "start_point", "end_point" for multi-city trips
}, data_mode_override="sandbox")      # omit for the default (cache-first, real APIs on a miss)
```

`run(req, *, offline=False, now=None, progress=None, cache_ttl_hours=None, data_mode_override=None)`:

| Parameter | Meaning |
|---|---|
| `offline` | Replay only from the exact-request cache; raises instead of touching the network. |
| `data_mode_override` | `"sandbox"` or `"live"`. `None` keeps the current mode (env `TRAVAI_DATA_MODE`, default `live`, which means cache-first). Process-wide. |
| `progress(stage, message)` | Optional callback for a progress screen (stages: resolve, search, flights, lodging, activities, transport, feasibility, done). |
| `cache_ttl_hours` | Refetch cached results older than this. `None` keeps everything (tests, replay). Process-wide. |
| `now` | Override the clock (tests). |

It returns the research output (see [Output at a glance](#output-at-a-glance)). Keys starting with `_` are private;
`_schema_errors` should be empty.

### Request fields

| Field | Meaning |
|---|---|
| `origin` | IATA code (`DEN`) or a city/address (`Denver, CO`). A city enables road routes from the origin. |
| `destinations` | One or more places, in any form (`"Tokyo"`, `"Japan"`, `"Paris"`). Ambiguous names are resolved and the assumption is recorded in `notes`. |
| `start_date`, `duration_days` | Trip starts on this date and lasts N days: you arrive on day 1 and leave on day N, so lodging is N-1 nights and the return flight is on day N. A 1-day trip returns the same day and has no lodging. (Before 2026-12-05 this booked N nights and returned on day N+1.) |
| `travelers`, `budget`, `currency` | Budget is in `currency`; all output prices are normalized to it. |
| `transport_modes` | Any of `flight`, `drive`, `train`. Controls which flights and ground legs are searched. |
| `start_point`, `end_point` | Optional ordering for multi-city trips. |

A request with a past `start_date`, no destination, fewer than 1 traveler or day, or a budget of zero or less returns
`status: "error"` without running any searches.

## Sandbox mode (recorded flights and hotels)

Ignav and SerpApi quotas are small, so flights and hotels are answered from recorded real responses instead of live
calls. This is the default (see [Running it](#running-it)); the recordings are built from the cache with `scripts/build_sandbox_index.py` and live in `sandbox_data/`, which is local and gitignored.

How it answers a search (`research/sandbox.py`):

1. **Exact recording** of the same route or city, dates, party size and currency: returned as recorded, marked as a
   snapshot (`confidence.notes` says when it was recorded).
2. **Nearest recording** for the same route or city: returned as an **estimate**. Prices are rounded up, `confidence` is
   `low`, and `price.estimate_method` says what the recording was for. Flights allow a departure within 14 days and a
   trip length within 4 nights. Hotels allow check-in within 120 days. Other currencies are converted and rounded up.
3. **Nothing close:** a `gap` ("no recorded fares close enough"), and the search is appended to `sandbox_misses.jsonl`.

Prices and links are never invented, and `retrieved_at` stays the original recording time. Flight times are not shifted
to fit your dates. An estimate for other dates gets a Google Flights search link, not the recorded booking link, because
that link is for the recorded date. Every sandbox run adds a note saying the prices are recorded snapshots and when they
were captured. With no flights found, `status` is `partial` and the feasibility verdict is `unknown`.

### Live flights and hotels for a demo (opt-in)

By default, flights and hotels come from recordings. For a demo that shows real, current prices, set
`TRAVAI_LIVE_FLIGHTS_HOTELS=1` in the environment of whatever runs the agent (the backend, `run_agent.py`). It needs
`IGNAV_API_KEY` and `SERP_API_KEY` in `researchAgent/.env`. It is a separate switch from `TRAVAI_ALLOW_NETWORK`, which
stays unset (the backend still refuses to start with that one).

- **What may go live:** only Ignav (fares and booking links) and SerpApi (hotels), plus Geoapify as before. Web search,
  advisories, exchange rates and Wikivoyage stay cache-only, and every `claude -p` call stays tools-off.
- **Cache first.** An identical request already in the cache is reused (no call). The backend's `cache_ttl_hours` still
  applies, so entries older than that are refetched live. Live responses are written to `live_cache/`, which is
  gitignored, not to the committed `tests/fixtures/`.
- **A per-trip cap:** at most `MAX_LIVE_PROVIDER_CALLS_PER_TRIP` (20; override with `TRAVAI_LIVE_MAX_CALLS`) real calls.
  A trip normally needs about 8 to 15 (a fare search per airport, up to 3 booking links per search, one hotel search per stop).
  Cached requests do not count. Past the cap the run goes on and uses recordings; it does not stop.
- **Fallback, never a made-up price.** A live call that fails, has no key, hits the cap, or finds no fares or priced hotels
  falls back to the closest recording. The price's `confidence.notes` says "Live Ignav lookup failed (HTTP 401); showing a
  recording." and it keeps its original `retrieved_at`.
- **How to tell live from recorded:** live prices have no "snapshot" note and a fresh `retrieved_at`. The run's `notes` say
  "Live lookups: N flight/hotel provider call(s)...", `_usage.live_provider_calls` has the count, and `feasibility.reasoning`
  says whether the prices are live quotes, recorded snapshots or a mix.
- **Not for tests or CI.** Synthetic test data is never looked up live, and an offline run never goes live.
- **Quotas:** every live search spends Ignav and SerpApi quota (see Data sources and quotas). Check what is left first, and keep the
  recorded sandbox as the default and the fallback for the backup video.

### Synthetic test data (safe to commit and push)

Synthetic data is **never a silent fallback**: with no recordings and no choice, the store is empty and flight and hotel searches become gaps, so a demo cannot show generated prices by accident. Ask for it explicitly with `TRAVAI_SANDBOX_DATA=synthetic` (unit tests, CI, checking the pipeline). The default is `recorded`.

- **How it is made:** `scripts/fit_synthetic_params.py` reads the local recordings and writes `synthetic_data/params.json`,
  which holds **aggregate numbers only** (per-route and per-city price spreads, a distance-to-price fit, city centres to 2
  decimals, approximate airport coordinates). `research/synthetic.py` then generates a response on demand for any request,
  seeded by the request, so the same request always gives the same answer and every route, date and party size is covered.
  Only routes between airports listed in `params.json`, and cities with fitted parameters, get an answer; anything else is a gap.
- **What is invented, not fitted:** the season swing (+/-12% across the year), the one-way discount (62% of a round trip),
  stop counts, layover hubs, flight times and the hotel names. Treat price levels as plausible, not accurate.
- **Always visibly fake:** ids start with `synthetic-`, carriers are "Synthetic Air A-D", hotels are "Synthetic Hotel NNNN",
  links point at `synthetic.invalid`, `source.provider` is `synthetic`, every price is `price_type: "estimate"` with
  `confidence: low`, and the run's `notes` start with "SYNTHETIC TEST DATA". Nothing recorded is reused (a test checks this
  whenever the recordings are present).
- **Use it for:** unit tests, CI, checking the pipeline and the schema end to end. **Do not** use it for the live demo or for
  any claim about real prices or agent accuracy.

### Sample outputs for the rest of the team (`sample_outputs/`)

Committed, ready-made research outputs for all 13 cases in `tests/test_cases.json`, so the backend and frontend can build
against the agent with no keys, CLI, network or recordings. Flights and hotels are synthetic (visibly fake); places,
advisories and transport are replayed from the committed cache. **See `sample_outputs/README.md`** for the case list, what
each case tests, how to read prices (`basis` differs by category) and known caveats. Regenerate with:

```bash
python3 scripts/make_sample_outputs.py [case-id ...] [--out DIR]    # offline, free, about 15 s for all cases
```

The script (`scripts/make_sample_outputs.py`) forces `TRAVAI_SANDBOX_DATA=synthetic`, clears `TRAVAI_ALLOW_NETWORK`, runs
`run(..., offline=True)` per case, drops `_`-prefixed keys, and writes `index.json`. A case the cache cannot answer is
reported as SKIPPED. It never uses `sandbox_data/`, so nothing recorded from Ignav or SerpApi can leak into the files.

### Recording and refilling data

```bash
python3 scripts/record_sandbox.py                   # DRY RUN (default): prints the planned calls and the most they could cost
python3 scripts/record_sandbox.py --live            # make the calls. Needs IGNAV_API_KEY and SERP_API_KEY
python3 scripts/record_sandbox.py --live --only flights --max-ignav 40 --max-serp 40
python3 scripts/build_sandbox_index.py              # REQUIRED after recording: cache -> sandbox_data/*.jsonl
python3 scripts/record_sandbox.py --from-misses 5   # dry run: only the 5 most-requested searches the sandbox missed
```

- The trip grid is the `TRIPS`, `GAP_FLIGHTS` and `GAP_HOTELS` lists in `scripts/record_sandbox.py`. Edit them to record
  different trips. `--base-only` skips the gap-fill list.
- Calls already in the cache are skipped, so it is safe to stop and re-run. `--max-ignav` and `--max-serp` cap the calls
  made in one run. It stops at once on HTTP 401, 402, 403 or 429, and skips (and reports) a single search or booking link
  that Ignav rejects.
- Each Ignav search is followed by up to 3 booking-link calls, so a flight search costs up to 4 calls. A hotel search
  costs 1. Ignav only searches dates up to about mid-November 2027.
- Recorded requests mirror the agent's exactly, but airports and city names are written by hand. If the agent resolves a
  different airport or spells a city differently, that one request will miss in sandbox mode.
- `sandbox_data/*.jsonl` is rebuilt from `tests/fixtures/http_cache/`. It is gitignored: both hold real provider responses,
  so check each API provider's terms on redistributing them before committing them to a public repo.

## How it works

The agent is a deterministic pipeline. `claude -p` (Claude Code in headless mode) is used only for judgment steps, so
no Anthropic API key is needed, and the flow is easy to test and cap.

```
request
  │
  ├─ validate ──────────────── past date, zero budget, no destination -> status "error" (no searches run)
  │
  ├─ resolve  [claude -p] ──── destinations -> city, country, airports (with commercial service), local currency,
  │                            cost tier, State Dept country name, Wikivoyage title. Geocode each stop (Geoapify).
  │
  ├─ in parallel
  │    ├─ flights ───────────── Ignav search -> pick a price/time spread -> booking links
  │    ├─ lodging ───────────── SerpApi Google Hotels, one search per stop
  │    ├─ advisories ────────── State Dept RSS feed
  │    └─ activities (per stop)
  │         Geoapify places + Wikivoyage listings -> enrich [claude -p] -> price layers 1-4
  │
  ├─ ground transport ──────── routes (Geoapify), airport transfers, intercity legs and flights
  │
  ├─ feasibility ───────────── cheapest realistic total vs budget -> verdict
  │
  └─ validate against schema -> output
```

### Flights (Ignav)
- One round-trip search, or two one-way searches when the start and end cities differ. Intercity flights between stops
  are one-way searches.
- Ignav returns dozens of itineraries per search. The agent keeps up to 6 that give the planner a real trade-off: the
  cheapest two, the fastest, the fewest stops, the cheapest with at most one stop each way, and a mid-priced option.
- Search results carry no booking URL, so each kept flight costs a second request (`booking-links`, about 12 s each,
  run in parallel). If the airline's own link matches the search price within 2%, the flight is marked `verified`.
- **Ignav prices are for the whole party, not per person**, so flight prices use `basis: total_all_travelers`.

### Lodging (SerpApi Google Hotels)
- One search per stop, split evenly across nights. Up to 12 priced properties per stop, with the nightly rate, the stay
  total, rating, coordinates and a link.
- Searches use up to 2 adults, so prices are per room. For more than 2 travelers the feasibility estimate assumes
  `ceil(travelers / 2)` rooms.

### Activities
1. **Candidates.** Geoapify places around the city centre (sights, museums, heritage, parks, entertainment,
   restaurants, nightlife, markets), merged with **Wikivoyage see/do listings**, which are curated and rank above raw OSM
   results. For trips of 3+ days, the LLM also proposes 3 day trips (geocoded; round-trip travel time is an LLM
   estimate and labelled as such).
2. **Enrichment** (one batched `claude -p` call per 30 places). English name (using OSM's English name when present,
   otherwise a translation), category, visit duration, a one-line description, and a keep/drop flag. Translated names are
   marked `name_source: "llm_translation"` and get lower confidence; the original name is kept in `name_local`.
3. **Pricing.** Four layers, tried in order. The layer used is recorded in `price.price_layer`.

| Layer | Source | Price type | Notes |
|---|---|---|---|
| 1 `osm_fee` | OSM `fee=no` tag | `published_rate` | Only means "free". `fee=yes` carries no amount. |
| 2 `wikivoyage` | Wikivoyage `price=` text | `published_rate` | Parsed to an amount and currency. If several amounts appear (range, adult/child), the highest is used and the price is flagged ambiguous. A bare number with no currency is refused unless the local currency is known. |
| 3 `web_search` | Claude web search, top 12 unpriced places per stop | `published_rate` | Only accepted when a page that states the price is cited. The model is told never to estimate. |
| 4 `category_estimate` | Category base cost x country cost tier | `estimate` | Set high on purpose. Low confidence. Always has `estimate_method`. |

   Names are matched to Wikivoyage entries at a 0.9 similarity threshold (0.75 if within 200 m), because early versions
   priced the wrong place when thresholds were looser.
4. **Opening hours** are parsed from OSM only for simple forms (`Mo-Fr 09:00-18:00; Sa off`). Anything complex is
   omitted rather than guessed. A close time earlier than the open time means the place closes after midnight.

### Ground transport
- Road route from the origin to the first stop when `drive` is allowed and the origin is a city (Geoapify; fuel is an estimate).
- Airport to city transfer. If the arrival airport is more than 80 km from the city (for example flying to Poland for
  Lviv), it is costed as a bus/train, not a taxi.
- Between stops: drive routes, train estimates (no live rail data, so labelled low confidence), and one-way flights.
- A rental-car estimate when the user can both fly and drive.

### Advisories
US State Dept RSS feed, matched by country name. Levels map to `normal`, `caution`, `reconsider`, `do_not_travel`.
`map_data_reliability` is set to `poor` for Level 4 with conflict language, `uncertain` for Level 3 or 4, else `good`.
A destination with no matching entry is recorded as a gap, never assumed safe.

**Areas inside a country** (`research/advisory_regions.py`). The advisory text often singles out places that are worse than
the country level, for example "Do Not Travel to the Nairobi neighborhoods of Eastleigh and Kibera due to risk of crime".
The parser finds sentences that start with "Do not travel to", "Reconsider travel to" or "Exercise increased caution in/near"
and copies the area and the "due to" reason into `advisories[].regions[]`:

```json
{"level": "do_not_travel", "area": "the Nairobi neighborhoods of Eastleigh and Kibera",
 "reason": "risk of crime and kidnapping", "mentions_destination": true}
```

- Plain regular expressions, no model, so nothing is invented: `area` is text copied from the advisory (cleaned of hidden
  characters, capped at 200 characters, at most 12 per country). The advisory text is untrusted web content and is only
  matched, never obeyed (product rule 6).
- A sentence about the whole country (its area is the country name, or the advisory's own headline) is not an area.
  "Do not travel to these areas" names nothing and is skipped.
- `mentions_destination` is true when the area text names one of the trip's cities. When it is, the run also adds a note.
  It can still mean only part of the city, so the UI must show `area`, never only a flag.
- `level` is the advisory's wording for that area, so it can be stricter than the country level (a `caution` country with
  a `do_not_travel` area). The UI should warn on the strictest level it shows, then let the user proceed (product rule 4).
- Limits: names are free text and are not geocoded, so there is no map layer. Only the State Department feed is read.
  In the cached feed, 54 of 218 countries have at least one area (73 areas in all). A country whose advisory lists areas
  in a form the patterns do not know (for example bullet lists after a bare heading) returns fewer areas than the page shows;
  `source_url` always points to the full text.

### Distances between places (`research/distances.py`)
Every activity and lodging option has a `location` (`lat`, `lng`). Two tools turn that into distances:

1. **`distance_to_center_km`, on every item, free.** Straight-line km to the centre of the nearest stop, rounded up to 0.1.
   Computed in every run with no API call. Use it to group activities by area and to spot a far-out hotel. It is **not** a
   travel distance: roads are about 1.2 to 2 times longer (more for short hops).
2. **`distance_matrix`, on demand, spends Geoapify credits.** Distance (km) and time (minutes) between every pair of points.
   For the planner, on the shortlist it is actually considering, not on every candidate.

```python
from research.distances import matrix_for_items, distance_matrix, estimate_credits

day = [a for a in output["activities"] if a["id"] in todays_ids]       # items need an `id` and a `location`
m = matrix_for_items(day, mode="walk")                                  # modes: walk, drive, bicycle (road) or transit (estimate only)
m["ids"]          # row and column order
m["km"][i][j]     # from ids[i] to ids[j]; None when there is no road route
m["minutes"][i][j]
m["method"]       # "road" (Geoapify) or "estimate" (see below). Show "about" for estimates.
m["credits_used"], m["note"]
estimate_credits(40, 40)   # what a road matrix of this size would cost, before you spend it
```

- **Road method:** Geoapify Route Matrix, one POST per block of up to 31 x 31 points (the API's limit is 1,000 cells per
  request). Cost is about `max(s, t) x min(s, t, 10)` credits per request: 30 x 30 is about 300 credits, 40 x 40 is about
  730, 90 x 90 is about 2,900. The free plan has **3,000 credits a day shared by every run, test and teammate**, so keep the
  list to a day's shortlist. Answers are cached on disk by request, so asking again is free.
- **Credit cap:** `max_credits` (default 1000) limits one call. Over the cap it makes no request and returns the estimate,
  saying why. Only requests that are not already cached count, and `credits_used` is what was really spent (0 for a replay).
- **Daily ledger** (`research/credit_ledger.py`, `scripts/credits.py`). Every real matrix request is appended to
  `credit_ledger.jsonl` (gitignored, this machine only) at its formula cost, so we know where we stand before Geoapify's
  dashboard updates. A matrix is refused (estimate returned, reason in `note`) when it would eat into the daily limit
  minus a reserve. Defaults: `GEOAPIFY_DAILY_CREDITS=3000`, `GEOAPIFY_CREDIT_RESERVE=500` (held back for places, geocoding
  and routing, which are not counted). "Today" is the UTC day.

  ```bash
  python3 scripts/credits.py show                       # recorded today, what is left for matrices
  python3 scripts/credits.py add 120 --note "Fernando's run"   # credits spent elsewhere (teammates share the key)
  python3 scripts/credits.py add -40 --note "dashboard says less"   # correct drift once the dashboard updates
  python3 scripts/credits.py history 7
  ```

  It counts matrices only, one machine only, and the formula's cost, not Geoapify's reported charge: read it as a floor and
  reconcile with the dashboard.
- **Never raises on Geoapify trouble.** No key, a cache miss while offline, a quota error or the per-trip budget all return
  the estimate with the reason in `note`. Check `method`.
- **Estimate method:** straight line x a detour factor, at 4 km/h walking and 25 km/h driving, rounded up (product rule 1).
  The factor is 2.1 under 0.5 km, 2.0 under 1 km, 1.7 under 2 km and 1.5 beyond, because short hops detour far more than long ones.
  It is set above the worst case in a live Geoapify walking matrix of 992 pairs across central Paris (2026-11-29; the real
  matrix is kept in `tests/fixtures/geoapify_matrix_paris_walk.json` and a test checks the estimate never undercuts it). One
  city, walking only: expect the estimate to run about 40% above the road distance on average, and recheck it before relying
  on it elsewhere. Free, offline
  and instant, and the only option for `transit`, since Geoapify has no transit routing for most cities.
- Each request counts against the per-trip HTTP limit (`Limits.max_http_calls`) when called inside a `run()`.
- Not in the default output: a full matrix for 90 activities would be 8,100 cells and the whole day's credits. The planner
  (`backend/app/agents/planner/`, Jake) decides which places to measure.

### Feasibility
`estimated_minimum_total` = cheapest flights + a lodging baseline + food/local transport + driving/rental where relevant.
- Lodging uses the median of the 6 cheapest nightly prices per city, times nights, times rooms.
- Food and local transport use the LLM's per-person daily cost, set high. **Activities are not included.**
- Verdicts: `comfortable` (up to 65% of budget), `tight` (85%), `very_tight` (up to 115%), `likely_impossible` (over 115%).
  The 15% margin exists because the estimate is only good to roughly that much, so a 2% overshoot is not reported as impossible.
- If flights or lodging could not be priced, the verdict is `unknown`, and the reasoning says what was missing.

### Output status
`ok` (enough for the planner), `partial` (a category is missing, see `gaps`), `infeasible` (clearly over budget, but
the cheapest options found are still returned), `error` (invalid request, or nothing usable).

## Output at a glance

See `schema/research_output.schema.json` for the full definition. For a real example, run `python3 scripts/run_agent.py tokyo-5d-5000 --offline` and open `tests/outputs/tokyo-5d-5000.json`.

- Every priced item has a `price` with `amount`, `currency`, `basis` (`per_person`, `per_night`, `total_all_travelers`...),
  `price_type` (`live_quote`, `published_rate`, `estimate`), `retrieved_at` and `price_layer`. Prices in another currency
  also carry `amount_normalized` and `fx_rate`.
- Every item has a `source.url` and a `confidence` (`level`, `verified`, optional `notes`).
- `gaps` lists what was tried and not found. The planner must not assume those things exist.
- `notes` records assumptions (for example "Paris interpreted as Paris, France").

## Data sources and quotas

| Data | Source | Free allowance | Notes |
|---|---|---|---|
| Flights | Ignav | 1,000 requests | 1 per search + 1 per booking link. A typical trip uses about 8 to 15. |
| Hotels | SerpApi | 250 searches/month | 1 per stop. |
| Places, geocoding, routing | Geoapify | 3,000 credits/day | About 10 to 20 calls per stop. No transit routing for Tokyo. |
| Curated attractions and prices | Wikivoyage | free | Cached by page. Requests are batched and back off on 429s. |
| Advisories | travel.state.gov RSS | free | |
| Currency | Frankfurter, then open.er-api.com | free | Frankfurter lacks some currencies (UAH, for example). |
| Judgment steps | `claude -p` | your Claude plan | About 5 to 10 calls per stop (resolve, enrichment batches, web price search, day trips); each takes seconds to a few minutes. |

## Security and limits

All outbound requests go through `core._fetch`, which uses the guard in `research/security/fetch_guard.py`: https only, hosts on `FETCH_ALLOWED_HOSTS` (and their subdomains), public IP addresses only, connection pinned to the checked IP, size cap, redirects re-checked (and refused on POST). Wikivoyage and FX calls use `core.raw_get`, which applies the same guard. Nothing else in `research/` may open a connection or run a subprocess (`tests/security/test_wiring.py` checks this).

Each `run()` has a per-trip budget (`research/security/config.py`): HTTP requests, model calls, cost and time. Cache hits are free, so an offline replay uses none. When a limit is hit the run stops, the status becomes `partial`, and a gap says why. Pass `limits=Limits(...)` to change them. The output has a private `_usage` (calls, tokens, cost, `stopped_by`) next to `_schema_errors`; strip both before storing or sending to the frontend.

Links the web search returns are only shown, never fetched, and must be well-formed http(s) URLs with no credentials, IP-address host or odd port.

## Caching and offline replay

Every HTTP and `claude -p` call is cached on disk under `tests/fixtures/` (`http_cache/`, `llm_cache/`, `wikivoyage/`),
so reruns are free and deterministic. This is also why the default run is "cache-first", not always live (see "Does a run call the real APIs?"). API keys are removed from cache keys and stored bodies. Delete a cache file to
force a refresh. `--offline` raises an error instead of touching the network, so use it to confirm a run is fully
reproducible. Cached prices and availability date from **2026-11-22**.

Failed requests are not cached, which matters for one case: a currency Frankfurter lacks falls back to the second
source, and offline mode handles that explicitly.

## Tests

- `tests/test_pricing.py`, `tests/test_agent_units.py`: unit tests for price parsing, name matching, Wikivoyage lookup,
  hours parsing, request validation, flight selection and estimates.
- `tests/test_sandbox.py`: sandbox matching (exact, nearest date, party-size scaling, currency, name normalization, misses)
  and the agent's labeling of estimates, with hand-made data and a guard that fails if sandbox mode touches the network.
- `tests/test_synthetic.py`: the synthetic generator (deterministic, covers any date, visibly labeled, schema-valid, no recorded
  data leaks into `params.json` or the output).
- `tests/test_cases.json`: 13 input cases with expectations: the 5 proposal scenarios (Tokyo, Colorado Springs day trip,
  Europe, Japan for a month on $500, Ukraine) plus group travel, a non-USD budget, an ambiguous name, a remote destination
  and invalid input.
- `tests/run_cases.py`: runs the cases and checks the schema, status, counts, verdict, source links, currency
  normalization and case-specific rules. Statements that need a human are listed as `MANUAL` in
  `tests/outputs/report.md` and never counted as passed.

## Layout

```
schema/research_output.schema.json   output contract for the planner
research/
  credit_ledger.py  local tally of Geoapify credits spent on matrices (see scripts/credits.py)
  distances.py    distance_to_center_km on every item, plus the on-demand distance matrix
  advisory_regions.py  sub-country areas parsed from advisory text
  agent.py        pipeline: resolve, flights, lodging, advisories, transport, feasibility
  activities.py   places, enrichment, day trips, pricing layers 3-4, opening hours
  pricing.py      pricing layers 1-2, price parsing, Wikivoyage index and matching
  sources.py      Ignav, SerpApi, Geoapify, State Dept, FX clients
  compact.py      planner_view(): slim output for the planner
  sandbox.py      sandbox mode: nearest-match lookup over recorded flights and hotels (or synthetic data)
  synthetic.py    synthetic flight and hotel responses generated from aggregate statistics
  core.py         .env, HTTP/LLM disk cache, data mode, claude -p wrapper
sandbox_data/     compact recorded flights, hotels and booking links (built by scripts/build_sandbox_index.py; local, gitignored)
synthetic_data/   params.json: aggregate statistics for the synthetic generator (scripts/fit_synthetic_params.py)
scripts/          run_agent.py, record_sandbox.py, build_sandbox_index.py, top20_tokyo.py (pricing demo on 20 Tokyo landmarks)
tests/            unit tests, test_cases.json, run_cases.py, fixtures/ (caches), outputs/ (generated, gitignored)
```

## Integrating with the backend (for Jake)

The agent is a plain Python function, so the FastAPI backend can import it directly. There is no separate service.

### What the backend has to know

1. **It is slow and blocking.** A live run takes roughly 1 to 5 minutes (booking-link lookups and web price search
   dominate). Never call it inside a request handler. Start it as a background task and let the UI poll for progress.
   A replay from cache takes about a second.
2. **It needs the right environment on the server.** `.env` with the three API keys, and the Claude Code CLI
   (`claude`) installed and logged in for the user the server runs as. If `claude` is missing, the judgment steps fail.
3. **Set `cache_ttl_hours` in production.** The default keeps cached results forever, which is right for tests but would
   serve stale flight prices. `cache_ttl_hours=24` refetches anything older than a day.
   It is a process-wide setting, so use one value for all runs.
4. **Never trust a price without checking its fields.** Every price has `price_type`. `estimate` means no source was
   found. Show those differently in the UI. `confidence.verified` is true only for flights whose booking link matched
   the search price.
5. **Handle `status`.** `ok` and `partial` mean usable data. `infeasible` still contains the cheapest flights and
   lodging, so the planner can explain the gap. `error` means the request was invalid, or nothing usable was found; the
   reason is in `gaps` and `notes`.
6. **`run()` can raise** (network trouble that survived retries, `claude` missing). Catch it, mark the run failed, and
   surface a generic message. The output also contains a private `_schema_errors` list. It should be empty; strip any
   key starting with `_` before storing or sending to the frontend.

### Calling it

```python
from research.agent import run

def do_research(run_id: str, request: dict):
    def progress(stage, message):                  # stages: resolve, search, flights, lodging, activities,
        db.update_progress(run_id, stage, message) # transport, feasibility, done
    try:
        out = run({**request, "request_id": run_id}, progress=progress, cache_ttl_hours=24)
        out = {k: v for k, v in out.items() if not k.startswith("_")}
        db.save_research(run_id, out)              # e.g. a JSONB column; see below
    except Exception as e:
        db.fail(run_id, str(e)[:300])
```

A FastAPI shape for it (state in your Postgres, not in memory):

```python
@app.post("/research")
def start(req: TripRequest, tasks: BackgroundTasks):
    run_id = db.create_run(req)
    tasks.add_task(do_research, run_id, req.model_dump())   # run in a worker/thread, not the event loop
    return {"run_id": run_id}

@app.get("/research/{run_id}")
def status(run_id: str):
    return db.get_run(run_id)    # {status, stage, message, ...} for the progress screen
```

`TripRequest` must produce the fields in the request table above (`origin`, `destinations`, `start_date`,
`duration_days`, `travelers`, `budget`, `currency`, `transport_modes`).

The progress messages match the proposal's progress screen, for example "Found 6 flights", "Found 12 places to stay",
"Found 92 activities".

### What to store and what the planner reads

- **Store the whole output** as one JSON document per run (`request_id`, request, output, `generated_at`). Every item has
  a stable `id`, a price with `retrieved_at`, and a `source.url`. The planner needs prices and links to be saved with
  each option, so no extra bookkeeping is needed. If you want per-option rows, split by `flights`, `lodging`,
  `activities` and `ground_transport` and key on `id`.
- **Do not hand the full output to the planner.** It is large: about 27k tokens for Tokyo and 73k for a three-city trip.
  Use the slim view instead, which keeps what the planner needs (prices, durations, opening hours, coordinates, day-trip
  travel times, `est` flags) and is about 5k to 6.5k tokens:

```python
from research.compact import planner_view
view = planner_view(out, max_activities=60)    # activities sorted: sourced prices and higher confidence first
```

  The view keeps `id`s, so the planner can answer with ids and the backend can look the full item up in the stored output.
  `max_activities` is a cap across all stops. Raise it for multi-city trips.

### How the planner should use the fields

- **Budget:** use `price.amt` (already normalized to the request currency) with its `basis`. Flights are the total for
  all travelers. Hotel nightly prices are per room. Activity prices are `per_person`, so multiply by travelers.
- **Never overstate certainty:** items with `est: true` are category estimates set high. If the plan relies on them, say so.
- **Impossible budgets:** if `feasibility.verdict` is `likely_impossible` (status `infeasible`), tell the user honestly.
  Use `feasibility.breakdown` and the cheapest flights and lodging in the output to explain why, instead of building
  three plans that cannot fit.
- **Safety:** if `advisories` contains `do_not_travel` or `reconsider`, lead with the warning, then let the user proceed.
  `reliability` of `uncertain` or `poor` means map distances and times may be off.
- **Missing data:** anything in `gaps` does not exist as far as the planner knows. Do not invent a replacement.
- **Schedules:** `hours` uses local 24h times, and a close time earlier than the open time means after midnight.
  Activities without `hours` have unknown hours; do not assume they are open all day.

### Handing over test data before the backend is wired up

`tests/outputs/` is generated and not committed. Replaying a test case writes a real output to
`tests/outputs/<case-id>.json` for free (13 cases: Tokyo, a drive-only day trip, a three-city Europe trip, an impossible
budget, Ukraine, and so on):

```
python3 tests/run_cases.py       # all 13, plus tests/outputs/report.md
python3 scripts/run_agent.py tokyo-5d-5000
```

## Troubleshooting

| You see | Cause and fix |
|---|---|
| `IGNAV_API_KEY missing from .env` (or SERP / GEOAPIFY) | Copy `.env.example` to `.env` and fill it in. `--offline` and `--sandbox` do not need the Ignav and SerpApi keys. |
| `CacheMiss: offline and not cached` | `--offline` only replays exact past requests. Run it live once, or use `--sandbox` for flights and hotels. |
| `sandbox: no recorded fares close enough` (in `gaps`) | No recording for that route near those dates. See [Recording and refilling data](#recording-and-refilling-data). |
| `status: "error"` with "Invalid request" in `notes` | Past date, missing destination, or a zero budget or traveler count. |
| Run fails in the resolve or enrichment step | `claude` is not installed or not logged in for this user. |
| Ignav answers HTTP 424 `unsupported_search` | The dates are outside Ignav's search window (about mid-November 2027 at the time of writing). |

## Known limits

- **Prices are not independently verified.** Ignav and SerpApi prices have not been compared with Google Flights or
  Booking.com by hand. Wikivoyage prices can be stale, and web-searched prices are only as good as the page found.
- **No live train or transit data.** Train legs, local transport and taxis are labelled estimates with low confidence.
- **Feasibility excludes activities** and assumes mid-range food, so it is a screening estimate, not a quote.
- **Day-trip travel times** are LLM estimates, and day trips are mostly priced by category estimate.
- **Hotel prices are for up to 2 adults per room.** Larger groups use a room-count assumption.
- **Ukraine-style cases.** The agent routes through the nearest operating airport and warns, but the overland border
  crossing and delays are not modelled, and Geoapify's map data may be out of date.
- **Name matching is conservative.** A real attraction can miss its Wikivoyage price because its name differs
  (for example "Kabuki-za" vs "Kabukiza Theater"). It then falls to the next pricing layer.
- **Sandbox flights match rarely.** Each route was recorded for one date, so on a recorded route with random dates only
  about 6% of searches found a close enough fare. Use dates near a recording, or record the trip first (`--from-misses`).
- **Running it requires Claude Code** installed and logged in on whatever machine runs the agent, including the backend server.
