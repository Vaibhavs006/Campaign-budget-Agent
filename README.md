# Campaign budget agent

An agent that reads one marketing request at a time and recommends where to fund ads, how much, and what is left unallocated. Every number in a decision is printed by a tool first and cited by source. Claude Code is the reasoning layer. No LLM SDK is used.

Output: `output.csv` (500 rows, one per scored request in `_challenge/dataset/marketing_requests.csv`).

## Setup

```
python3.11+ -m venv .venv
./.venv/bin/pip install pandas pillow
```

Data is read from `_challenge/dataset` (read-only, attached through SQLite). Override with `CBA_DATA_DIR`.

## Run the agent

The agent runs in batches. For each batch:

1. `./.venv/bin/python tools/prepare_batch.py --todo --size 5` lists the undecided cases.
2. For each case, run the tools to get the evidence:
   - `./.venv/bin/python tools/load_brief.py <client_id>` for the campaign brief.
   - `./.venv/bin/python tools/query_perf.py <case_id> [--ab] [--ads] [--peers] [--campaign ...] [--ad ...]` for outcomes, secondary rates, limits, and A/B tests. Results are cached in `cache/query_perf/`.
   - `./.venv/bin/python tools/inspect_creative.py <ad_id>` for media, copy, CTA and played-window segments. Results are cached in `cache/creative/`.
3. Write `decisions/<case_id>.json` (schema below), citing only numbers that a tool printed.
4. `./.venv/bin/python tools/validate_plan.py` checks budget, allocation sums, eligibility, scope caps and the latest visible ad limit.

## Evaluate

```
./.venv/bin/python tools/validate_plan.py
./.venv/bin/python tools/evaluate.py          # writes eval_report.md
```

The evaluator checks that every cited number appears in its named cache, the request row, or a source record; that analyzed comparisons name a retrieved A/B test; and that `decision_metrics` match the query cache unless marked `derived: true`. It also reads `sample_output.csv` for format reference only. It never feeds the decision step.

## Build the output

```
./.venv/bin/python tools/build_output.py              # full mode: fails if any decision is missing
./.venv/bin/python tools/build_output.py --partial    # writes only the rows that exist
```

## Architecture

```
_challenge/dataset/*.sqlite, *.csv, media/   (read-only input)
        │
        ├── tools/common.py          connect (read-only ATTACH), request loading, cache writing
        ├── tools/load_brief.py      campaign brief text
        ├── tools/query_perf.py      outcomes, secondary rates, limits, A/B tests, peers (cache/query_perf*)
        ├── tools/inspect_creative.py media type, copy, CTA, played-window segments (cache/creative)
        ├── tools/prepare_batch.py   lists undecided cases in batches
        │
        ▼
decisions/<case_id>.json             one per request (written by the reasoning layer from tool output)
        │
        ├── tools/validate_plan.py   budget, sums, eligibility, caps, latest visible ad limit
        ├── tools/evaluate.py        citation checks → eval_report.md
        └── tools/build_output.py    → output.csv (exact 8-column schema)
```

### Decision schema (`decisions/<case_id>.json`)

- `case_id`, `campaign_id`, `as_of`, `budget_usd`, `objective`
- `allocations`: `[{ad_variant_id, scope_id, allocation_usd}]`
- `unallocated_budget_usd`
- `decision_metrics`: per placement, `primary` and `secondary` with value, unit, status (confirmed/pending/proposed), limit and `meets_limit`
- `creative_recommendations`, `comparisons` (analyzed or proposed), `evidence_refs`
- `rationale`, `what_would_change`
- `evidence_used`: `[{tool, cache, cited: [{label, value}], source_id?}]`

## Key decisions

See `DECISIONS.md` for the full list. The main points:

- Only data as of the request's `as_of` date counts. Later reports are not used.
- The latest visible ad limit governs each placement. Limits effective after the as-of date are ignored. Provisional, preliminary, superseded and unsigned limits are ignored.
- Shared scope caps bind on the total. Equality at a cap or threshold passes and is flagged as zero margin.
- Ineligible scopes never back spend.
- Pending counts are never treated as zero.
- Bundled A/B edits are labelled bundled and are not credited to a single element.

## Results

- `output.csv`: 500 rows, 8 columns, all JSON fields parse, no empty required fields.
- `eval_report.md`: 500 of 500 decisions pass the evaluator.

## Status

See `PROGRESS.md`.
