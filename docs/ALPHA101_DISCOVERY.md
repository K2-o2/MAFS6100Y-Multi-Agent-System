# Alpha101 knowledge-assisted discovery

This profile implements the research decisions agreed on 2026-11-17 and the admission revision
confirmed on 2026-11-18. It reuses the current
HKUST provider, structured role runtime, point-in-time CSV service and C6 portfolio ledger.
The legacy `workflow` command and its archived v3 gates remain readable. The upgraded entry
point is `research discovery`; its policy is separate from the legacy 0.05/0.03 gates.

## Frozen research policy

- Train: 2000-01-01 through 2019-12-01; validation: 2020-01-01 through 2022-12-01.
- Final test: 2023-01-01 through the frozen data endpoint, currently 2026-09-30.
- Five trading-day open-to-open labels, lag one, five-day rebalancing. History windows may differ.
- Top/bottom 10% of eligible stocks, each leg 10% NAV; existing net-delta ledger; 1 bps one-way fee.
- Direction is chosen once from training mean RankIC, including for baselines and ablations.
- Current v2 development performance gate: validation benchmark percentile >= 50. There is no
  absolute RankIC floor or positive-net-return gate. RankIC still drives ranking/percentiles;
  cost-adjusted returns are still calculated at 1 bps and displayed, even when negative.
- The selected v2 training maximum similarity is strictly below 0.70. Archived v1 studies keep
  RankIC >= 0.01, percentile >= 60, net return > 0 and their own frozen similarity threshold.
- Novelty is a hard condition, using only training mean absolute daily Spearman correlations.
  Compare with all comparable Alpha101 baselines and prior development candidates. Undefined or
  inadequately covered comparisons cannot be declared low similarity. Structural AST identity
  rejects exact repeats; behavioral comparisons also identify affine and sign changes.
- Use three batches of five independent seeds. Each has at most two revisions after its initial
  version. Memory is frozen within each batch. Results are always saved; batch memory updates
  are visible starting with the next batch. Each candidate can use its own archived feedback.
- At batch end, rank eligible candidates by validation RankIC and greedily reject candidates
  too similar to previously selected signals. Ties break by candidate ID, never completion time.
- Every retained development candidate is sent to final test after the full list is frozen.
  Test qualification uses that study's frozen performance gates, with no test-driven sign changes,
  formula revisions or deletions. Annual diagnostics are descriptive, not acceptance gates.
- No significance tests. Pearson IC/ICIR and Spearman RankIC/RankICIR are separately named.

The configuration template keeps the similarity limit **null** until an explicit limit is
frozen. For the existing data, the user explicitly selected 0.70 and it is registered in
`artifacts/alpha101-benchmark-20261118-relative-v2/policy.json`. No existing freeze was overwritten.

See [v2 admission rules and retrospective comparison](ALPHA101_ADMISSION_V2.md). Current v2
qualification denotes relative-benchmark performance and independence, not profitability.

## Alpha101 catalogue and operator semantics

`discovery/alpha101.json` registers all 101 original formulas with the source PDF SHA-256.
`translations.json` contains 39 OHLCV/market-cap translations. Source:
[Kakushadze, 101 Formulaic Alphas, v3, Appendix A](https://arxiv.org/abs/1601.00991v3).
Missing VWAP, observed dollar-volume inputs for `adv`, and reliable historical industry fields
are not proxied into the principal suite. Translation and coverage exclusions are listed.
Selection is based on computability and coverage, never on realized performance.

`alpha101-array-v2` is a safe AST interpreter. It supports trailing sum/mean/std/min/max,
delay/delta/return, ts_rank/argmin/argmax, correlation/covariance, product/linear decay,
cross-sectional rank/scale, conditions, clipping, signed powers and numeric rank neutralization.
No `eval`, attributes, imports, indexing, comprehensions or model-generated Python execute.

Ranking uses average ties normalized to [0,1], matching the existing core. Standard deviation
uses ddof=0; covariance uses ddof=1; argmin/max counts from the oldest observation starting at 1.
Rolling windows are trailing, integer and strictly complete. Invalid arithmetic becomes missing.
Formula intermediates use historical membership and available inputs; the final signal is then
restricted to the common evaluation mask. This avoids circular rank/rolling warmup exclusions.

The first profile uses a 252-session common input-history screen and 95% minimum daily label
coverage. Similarity requires at least 60 days, 90% pair overlap and 90% usable dates. These
coverage settings are fixed before calculating candidate outcomes. Long histories beyond the
common warmup require a new policy version rather than a private sample change.

These are explicit uniform evaluation semantics, not a reproduction of WorldQuant's proprietary
historical portfolios or publication-reported performance. Both baselines and candidates use
the same interpreter, label definitions, common eligibility and portfolio accounting.

## Role integration

1. C1 states the objective under the immutable policy and adjudicates concrete issues.
2. C3 proposes a mechanism seed before any complete formula is retrieved.
3. C2 receives related and different-family references plus relevant failures and paired
   experimental experience from the batch's frozen memory. Facts, interpretations and measured
   evidence remain separate. The complete 101-entry catalogue is available as inspiration.
4. C3 proposes an expression, source IDs, expected improvement and one key-change ablation.
5. C4 independently challenges the expression and ablation; C3 answers; C1 adjudicates.
6. C5 copies both expressions and registers only supported capabilities. Unsupported essentials
   remain explicit; they cannot be counted as executed evidence.
7. C6 runs both expressions with the existing ledger. C7 calculates gates, benchmark position,
   nearest-reference similarity and strong-benchmark difference. The strong baseline is chosen
   on training scores, not hindsight from final-test results.
8. C1 reviews the measured feedback; C8 appends results and decisions, creates conditional
   experience from paired changes and records batch-end selection.

The eight discovery role operations have their own `prompts/discovery_*.md`, avoiding accidental
inheritance of legacy multi-horizon or threshold instructions. All actual model requests and
responses use the same audit runtime as the existing workflow.

Routing v2 passes the full challenge, defense and design ruling back on a failed design, with
the actual remaining revisions (2, 1, 0 across versions 1, 2, 3). A pre-measurement revision may
repair only its control or explanation. Distinct initial slots cannot reuse a primary AST;
an already measured identical primary/control pair cannot be submitted again. C1 cannot return
`evaluate` with unresolved blocking issues: one bounded semantic repair is requested instead.
Imported development failures keep their diagnoses while test metrics remain filtered.

## Commands

Run from the repository root. Install batch dependencies with:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[discovery,openai]"
```

Prepare a new benchmark. Existing output directories are never silently reused as new suites:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery benchmark --data-root D:\IP-26Fall\data-forward-filled-20261116 --output artifacts/alpha101-benchmark-NEW
```

Review `calibration.json`, then explicitly freeze a numeric threshold:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery freeze-threshold --benchmark artifacts/alpha101-benchmark-NEW --limit 0.70
```

Run the three batches with the configured HKUST key. This command makes real paid/quota model
requests. It remains blocked until the threshold has been frozen:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery run --data-root D:\IP-26Fall\data-forward-filled-20261116 --benchmark artifacts/alpha101-benchmark-20261118-relative-v2 --output artifacts/discovery/studies/study-relative-NEW --model deepseek/deepseek-v4-flash-0731 --history-index .local/history/index.sqlite3 --memory artifacts/discovery/studies/study-20261118-004/memory
```

Use repeatable `--memory PATH_TO_PRIOR_STUDY/memory` options to import development experience
from previous upgraded studies. Test-phase records and test metrics are filtered from snapshots.
Within-study updates require no extra command. Model budget: at most 500 requests and 6 million
reserved/accounted tokens; whole run deadline two hours, checked through the async runtime.

Discovery now reserves at most 32,000 output tokens per request and uses a 285-second gateway
timeout inside the 300-second call limit. For the verified pinned HKUST model, C5 uses strict
JSON Schema; other roles preserve the configured base mode. `--design-json-mode object` or
`--design-json-mode schema` explicitly overrides C5 formatting. These settings are audited;
there is no hidden provider fallback. The threshold in the existing v3 suite is already frozen
at 0.60 and must not be frozen again. The new relative-v2 benchmark is separately frozen at 0.70.

When only admission gates change, register a new benchmark identity without recomputing baseline
returns. A different date, cost, coverage or other execution setting is rejected by this command:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery derive-benchmark --source artifacts/alpha101-benchmark-20261117-v3 --output artifacts/alpha101-benchmark-RELATIVE-NEW --policy configs/alpha101-discovery.json --limit 0.70
```

Frozen numeric caches are reused read-only (same-volume hard links, or byte copies as fallback).
The derived manifest records the parent benchmark hash and `metrics_recomputed=false`.
The current relative-v2 directory already exists; use a fresh output for any later revision.

To exchange development memory between teammates, send the study's `research-evidence.zip`.
Import verifies member hashes and safe paths before modifying the local memory, and repeating
the same import does not add duplicate records:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery import-evidence --archive research-evidence.zip --memory .local/imported-study-memory
```

The imported path can then be supplied as `--memory .local/imported-study-memory`. The original
study snapshots remain unchanged; imported final-test records cannot enter development memory.

The completed 2026-11-18 study also provides `research-evidence-complete.zip`, compatible with
the same import command. It contains the final report, ledgers, executed source snapshot and
recovery audit. `development-factor-index.json` lists all 42 development versions separately
from final-test outcomes. Current workspace routing fixes are a later implementation; they
do not change the archived study's results or reopen its released test.

After `release.json` exists, evaluate every frozen development candidate:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery test --data-root D:\IP-26Fall\data-research-fullspan-20261117 --benchmark artifacts/alpha101-benchmark-20261118-relative-v2 --study artifacts/discovery/studies/study-relative-NEW
```

The test adapter verifies the release, benchmark, implementation and development-prefix hashes
before interpreting final outcomes. A prepared dataset must cover the test cutoff. Test prices
are mapped to the existing ledger only through this release-controlled adapter; the legacy
holdout lock has not been removed. Results stay under `final-test/`, outside development memory.

## Artifacts and workbench

- Benchmark: complete catalogue, inclusion/exclusion list, train/validation metrics, raw signals,
  source snapshot and fingerprint, full training-pair calibration, signal hashes, threshold file.
- Study: role inputs/outputs, per-version plans and results, main/control daily ledgers, SQLite
  append-only memory, immutable batch snapshots, source-code hashes, frozen release and an
  evidence ZIP with a per-member hash manifest. Code/protocols belong in Git; local artifacts
  and keys remain outside version control.
- Final test: full frozen candidate list, benchmark results, individual gate checks and
  `qualified` / `not_qualified` / `incomplete` labels. A failed computation is never disguised
  as an economic rejection or silently omitted from the report.

The workbench's **Knowledge & Benchmark** tab reads `/api/discovery`. It displays source
formulas, implementation/exclusion status, benchmark metrics, calibration and batch/test state.
CLI outputs for studies should use `artifacts/discovery/studies/<study-id>` to appear there.

The **Factor leaderboard** shows saved measured versions, with recovery attempts deduplicated.
Admission filters distinguish development selection, numerical eligibility awaiting selection,
and retrospective v2 screens of older results. Switch between training, validation and final
test/historical-review metrics; ordering stays fixed by validation RankIC. Expand a factor for
its expression, registered control, full metrics and the exact beaten/tied Alpha101 IDs. Strict
wins and ties are separate. The denominator is 36 comparable implementations, not all 101
catalogue entries. JSON export preserves the visible evidence, including losses and test marks.

The page also includes an interactive C1–C8 process diagram and a historical showcase. The
showcase uses validation evidence only (percentile >= 50, one best measured version per initial
candidate and policy, at most 12), retaining original admission and later-evaluation labels.
It reads saved artifacts without model calls or new backtests. See the
[Chinese workflow explanation and 11-case inventory](ALPHA101_WEB_SHOWCASE.md).

The bounded runner freezes initial history and records provider settings, including any
operation-specific reasoning override. Recovery validates the source, policy and input history,
then reuses only identical saved requests/responses. Replayed responses do not count as new API
requests, and failed requests remain charged to the campaign budget. Use a fresh output path:

```powershell
.\.venv\Scripts\python.exe -X utf8 tools/run_discovery_campaign.py --data-root D:\IP-26Fall\data-forward-filled-20261116 --benchmark artifacts/alpha101-benchmark-20261118-relative-v2 --output artifacts/discovery/studies/study-relative-NEW --history-index .local/history/index.sqlite3 --memory artifacts/discovery/studies/study-20261118-004/memory --challenge-reasoning none --constrain-knowledge-references
```

After a technical interruption, replace the history arguments with
`--resume-source artifacts/discovery/studies/<interrupted-study>` and another fresh output path.
Do not resume a completed study as another search attempt. The runner marks 2023+ evaluation as
historical review because the preceding study has already opened this window.

`--constrain-knowledge-references` encodes the existing retrieved-formula citation rule in C2's
provider JSON Schema: only `retrieved.references[].factor_id` values may occur in `reference_ids`.
Historical experiment/run IDs remain available as narrative evidence, not formula citation IDs.
The model still chooses the references and writes the interpretation. Per-call supplemental
provider schemas and allowed IDs are saved in `logs/<study>-provider-constraints.jsonl`; saved
responses keep their original provider settings during replay. No factor formula or metric is
script-generated by this formatting repair.

For recovery of an interrupted study with a finished evidence ZIP, optionally add
`--evidence-cache-source <the-same-interrupted-study>` to reuse its deterministic calculations.
The cache verifies the ZIP member hashes, frozen benchmark/policy, source data fingerprint and
each compiled primary signal. Similarity memoization requires identical full signal arrays,
training mask and policy. Missing or changed inputs use the original calculation or stop.
Every saved model request must still match its recorded input exactly before its response is
reused. Cache source code and reuse events are stored beside the recovery log. Reuse creates
no additional statistical trials and cannot open the final evaluation window.

The data preparation originally preserved the development prefix before test performance was
calculated; see `artifacts/discovery/data-prefix-check/verification.json`. The completed v1 study
has since opened that test window. Threshold comparisons on its saved outcomes are retrospective,
not a new independent test of the v2 policy; historical decisions stay unchanged.
