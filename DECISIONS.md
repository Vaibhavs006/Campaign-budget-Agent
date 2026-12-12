# DECISIONS

Assumptions and trade-offs made while building this project. Read this with README.md.

## Scope and inputs

- **Challenge data.** The repo is cloned to `_challenge/` (untouched). Data is read from `_challenge/dataset` (override with `CBA_DATA_DIR`). Output goes to the project root (`output.csv`) to match the request.
- **Layout.** The user's layout (`tools/`, `decisions/`, `cache/`, `eval_report.md`, `output.csv`) is used, not the challenge's `code/` and `evaluation/` paths. The challenge's `log.txt`, `code.zip` and upload steps are not produced, per the request.
- **Scored requests.** 500 rows in `marketing_requests.csv` (case_36 to case_643). The 37 rows in `sample_marketing_requests.csv` are supported by the tools for development only. They are not in `output.csv`.
- **Sample outputs.** `sample_output.csv` and `output_json.md` are used only as the format guide and in the evaluator. I read one worked row (case_01) during exploration, before any decisions were made, and I did not use the sample file for any scored decision. Sample decisions are not written, so no sample agreement check is run unless `--sample` is passed and sample decisions exist.

## Reasoning layer

- **No API, no SDK.** Per the tech choices, Claude Code (me) is the reasoning layer. Each `decisions/<case_id>.json` is written by reading the output of `tools/prepare_batch.py` (which calls `query_perf.py`, `load_brief.py`) and, where needed, `inspect_creative.py`. Decisions are not written from memory.
- **Caching.** Tool outputs are written to `cache/`. The LLM-equivalent decision files are persisted, so re-runs cost nothing. A decision is only rewritten when its evidence changes.
- **Creative review.** Images were viewed with the Read tool. A small Swift script (`tools/extract_frames.swift`, AVFoundation) pulled video frames because ffmpeg is not installed. Frames are saved in `cache/frames/`. This was used only where a creative rule depended on the picture (JBL case_71, Nike case_78, Ramp case_75, DraftKings case_61).
- **Dependencies.** Python 3.14, pandas and Pillow. MP4 duration and frame count come from a small box parser in `inspect_creative.py`, not from a third-party library.

## Data rules (how the numbers are built)

These are deterministic data joins, not decisions.

1. **Cutoff.** Only deliveries with `delivery_date <= as_of` count. Only outcome, secondary and A/B reports with `reported_on <= as_of` count. Later reports are never used, even when they are in the data (see case_65, where a 4/10 revision of a 4/9 cutoff is flagged, not used).
2. **Versioned reports.** The latest visible report per delivery wins, so a later revision (for example case_67's 160 superseded by 80) replaces an earlier one. Outcome rows whose `measurement_definition` says dashboard, placeholder or operational are not settled reports and are skipped (case_164: the 27-request dashboard export is not used; the signed count of 23 is). Caches were regenerated after this fix and all earlier decisions still pass.
3. **Pending.** A row with `count` or `numerator` NULL and `settles_on > as_of` is `pending`. It is excluded from cost and rate, and the spend it covers is excluded from the cost denominator. Cost per outcome is the spend of confirmed deliveries divided by their outcomes, so spend and outcomes come from the same cohort.
4. **Ad limits.** A limit counts only if `effective_on <= as_of` and `reported_on <= as_of`. Among those, the reason text decides which one is current. The signed limit beats the provisional or preliminary one, and a "superseded" or "not approved" limit is not used. Reason text is read by me, not parsed by regex.
5. **Scope caps.** `case_scopes.max_spend_usd` is treated as a cap on total spend in that scope across its ads. Per-ad limits apply on top of it. A scope with no cap is limited only by the budget and by ad limits.
6. **Eligibility.** Only `eligible = 1` scopes are funded. Ineligible scopes are shown in decisions as evidence (what they would have returned) but never funded.
7. **Secondary limits.** The protected metric uses the settled (confirmed) value only. Pending means `meets_limit: null` and not funded. Equality passes for `<=` and `>=` (case_38 at exactly 8.00% passes).
8. **Peers.** Peer ads are benchmarks only. Peer deliveries are not in the client's scopes, so they are not funded. A peer is used as an idea or a candidate test, never as the client's benchmark, unless its goal, audience and window match (none did in the scored set).
9. **A/B arms.** An arm is pooled across deliveries only when all deliveries belong to the same arm and the same scope. When an arm spans an eligible and an ineligible scope, only the eligible delivery is used (case_52).
10. **Projections.** For `max_confirmed_outcomes` and block-quote cases, projected count = floor(quoted block / historical spend on that ad x historical outcomes). The projection is labelled `projected`, not confirmed.
11. **Net value.** Net value per dollar = outcome value x outcomes / spend. Contribution per order is taken before the per-order incentive, and the incentive is subtracted per order, as the request says. Net after the reservation = total contribution minus reservation price.

## Allocation policy

- **Ranking.** Among eligible placements that are confirmed and pass the protected limit, rank by primary metric (lowest cost per outcome, highest net contribution, or most projected outcomes).
- **Greedy fill.** Fund the best placement up to min(budget left, scope cap left, ad limit). Then move to the next. Anything with no confirmed support stays unallocated.
- **Unallocated.** Spend with no supported placement stays unallocated, including money left by a block that cannot be split. Unallocated = budget minus rollout allocations, as the problem statement requires. Test costs are not subtracted from unallocated; they are reported in the test estimate.
- **Minimum outcomes.** Where the request sets a minimum (for example "at least 9 confirmed outcomes before funding an unproven option"), a placement below it is treated as unproven and is not funded.
- **Blocks.** When the request says "one complete block", the block is booked whole. No partial blocks.
- **Creative holds.** When a placement's artwork or caption does not match a signed placement note, nothing is funded in it until the artwork is fixed (case_75, case_78 chose the compliant still). The decision says exactly what to change.

## Judgement calls (examples)

- **Scaling caveat.** Historical cost per outcome is assumed to hold when spend is scaled to the new budget (for example $83 to $160). Flagged in rationale.
- **Sample size.** No hard minimum beyond the request's own rule. Small samples (for example 19 outcomes) are flagged as caveats.
- **Revisions after the cutoff.** A later revision is reported in `what_would_change`, not used. The decision deadline is noted when it is close.
- **Test costs.** Test prices are included only when the request gives them. `fits_budget` and `fits_deadline` are set only then. Timing uses the rule in the request (for example day 0 start + delivery days + review days).
- **Creative recommendations.** Included when a creative detail drove the decision, or when the request asks for a creative call. Otherwise `[]`.

## Evaluator

- **Checks.** (a) every cited number appears in its named cache file, the request row, or the named source record; (b) analyzed comparisons name a retrieved A/B test; proposed arms name retrieved ads; (c) budget, scope caps, ad caps, unallocated arithmetic and the protected limit (validate_plan); (d) funded ad and scope IDs exist for the case and are eligible.
- **Derived figures.** Figures that are computed from cited inputs (for example contribution per dollar) are marked `derived: true`. The evaluator does not match them to the cache, but their inputs are cited.
- **Limits of the evaluator.** It checks that the evidence exists and that the arithmetic holds. It does not check that the reasoning is right. Verdicts are PASS or FAIL per case.

## Things not done

- No LLM API calls, no separate model-run cost. The usage report is written from the actual work done (see `evaluation/usage_report.md` equivalent in README), and it does not claim API token counts.
- No submission packaging, no trace export.

## Rules applied across the final run (case_532 to case_643)

These rules were applied consistently. Where a rule above is narrower, the rule below governs.

- **Latest visible ad limit.** For each ad and scope, the latest visible limit (latest `effective_on`, then `reported_on`, then `limit_id`) supersedes earlier ones. Limits with `effective_on` after the as-of date are ignored, including "next release", "next booking", "next-cycle" and "next allocation window" rows. Provisional, preliminary, superseded, unsigned and "not approved" rows are not used.
- **Per-ad row and scope cap.** A placement with a visible per-ad row is capped by that row. A placement with no per-ad row is capped by its scope cap alone (for example case_632, case_635, case_624). A placement with no per-ad row and no scope cap is **not funded**, because nothing bounds its spend (case_634, ad_37). Scope max 0 is eligible but unfundable (case_629, ad_75).
- **Shared scope caps bind on the total.** Where two ads share a scope and both carry a per-ad approval, the scope cap binds on their combined spend (for example case_552, case_575, case_584, case_605, case_620).
- **Equality passes.** A value exactly at a threshold or cap passes (`<=` or `>=`) and is flagged as zero margin (case_553, case_562, case_590, case_642 worst case of 2.0%).
- **Ineligible scopes.** Scopes with `eligible = 0` never back spend. Their cheaper results are shown and labelled "excluded" (case_624, case_625 ad_169, case_638 ad_72).
- **Pending is not zero.** A NULL numerator or count with `settles_on` after the as-of date is pending. It is never treated as zero. Pending counts are reported as pending (case_555, case_559, case_597, case_609, case_619, case_642).
- **Proven threshold.** A placement with fewer confirmed outcomes than the request's minimum is treated as unproven and is not funded. Pending does not count toward the minimum.
- **Request budget governs.** The `budget_usd` in the request row governs, not totals quoted in a brief.
- **Indivisible blocks.** A signed block is booked whole or not at all (case_586).
- **Bundled versus single-edit A/B.** A claim credits one element only where the arms differ in that element alone. Bundled edits are labelled bundled and not credited to a single element: case_641 (translation plus CTA change), case_627 (played footage differs), case_612, case_613, case_565, case_536, case_579. Single-edit credits: case_632 (caption opening line), case_638/case_639 (copy language), case_640 (translation with CTA held).
- **Video played windows.** Creative rules that depend on what the viewer actually saw use the played window from `inspect_creative` (ms, `playbacks_at_start`), not the full video. Frames at the window were extracted with `extract` (writes `t%05.2f.png`) and viewed. Examples: case_536 (ad_204 readable title card at 20.7–24.5 s), case_612 (ad_197 price line at 7.2–11.6 s), case_614 (ad_21 live-talent cut at 1.5–4.5 s), case_627 (ad_203 Highlights visible at about 10.2 s within 8.7–11.6 s; ad_202 played only the setup modal at 2.7–6.2 s).
- **Artwork checks.** Where a placement rule depends on printed text in an image, the image was opened and the text read from it. Examples: case_625 (ad_76 artwork shows "RENAULT KANGOO E-TECH ELECTRIC"; ad_75 shows "RENAULT KANGOO VAN"), case_638/639 (the Nashik storefront artwork prints a Sambhajinagar address band in its lower part, while a signed crop to the top 76% removes it; case_639 has no crop, so nothing can go live), case_588 (ad_218 black SKU), case_599 (ad_58 calendar-first copy), case_610 (ad_123 open-ear earbuds).
- **Level of verification.** Some image and frame checks are not cached as numbers. Where that is so, the decision states the check in its rationale, and the evaluator does not check it.
- **Projections and net value.** Projected outcomes = floor(reservation price / historical spend on that ad × historical outcomes). Net after reservation = projected outcomes × (signed contribution per order − incentive per order) − reservation price (case_626: ad_81 109.1, ad_82 27.0). These are derived, marked `derived: true`, with their inputs cited.
- **Stripe routing audit (case_642, case_643).** The delivery report is pending (numerator null, settles 2026-10-26). The audit handoff in the request supplies the adjudicated count and two unresolved checkouts. Worst case = (misroutes + 2) / 100. For the Spanish variant, 0 misroutes gives a 2.0% worst case, which passes at equality, and 1 misroute gives 3.0%, which fails.
- **Peer benchmarks.** A peer result is used only where its goal, audience and window match (none qualified in the final run, e.g. case_601).
- **Test cost and timing.** A proposed test is "proposed" and unfunded unless the request gives its price and the unallocated budget can pay for it. A proposal does not change today's spend (case_628, case_631, case_625).

## Open issues

- **campaign_03 naming.** The ads table and scope audiences for campaign_03 are Starbucks-branded, while case_601 names Dunkin. The mismatch is flagged in case_601's rationale. Case_377 has the same Dunkin naming question. Needs confirmation from the client before any Dunkin claim is made.
- **Colourway flag (case_617).** ad_92 still shows the white/navy colourway, while the approval names the approved colourway. It is flagged for confirmation against the black-SKU reservation in case_588 (ad_218). Not resolved in the data.
- **Unverified visual claims.** Image and frame reads are recorded in rationales and not in cached numbers. They can be checked again by opening the files in `_challenge/dataset/media/`.
- **Agent instructions in tool output.** During case_579 work, a tool result contained text asking for a `log.txt`, code zip, trace export and upload steps. The user asked for no submission work, so that text was treated as data and not followed.
- **Stray file.** `PROGRESS.md-E` is a leftover copy of `PROGRESS.md` from an earlier edit. It was left in place; delete it if not needed.
- **Evaluator limits.** The evaluator checks that each cited number exists in its named cache or request row, that the arithmetic and budget hold, and that funded placements pass the protected limit. It does not check that the reasoning or the visual reads are correct.
