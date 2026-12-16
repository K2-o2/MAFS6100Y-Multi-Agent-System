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
- Current admission with the full 101-factor benchmark requires validation RankIC at or above
  benchmark percentile 50 and maximum comparable training similarity strictly below 0.60.
  Cost-adjusted returns, ablation evidence, C1 decisions and later-window scores are reported
  as research evidence.
- Historical study policies remain in their frozen manifests. The full Alpha101 admission
  evaluates every measured version, including versions outside the C1 selection.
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

Run `research mining admit --study STUDY_PATH` to register qualifying versions from a completed
full Alpha101 study in the Factor Library. [Historical v2 policy](ALPHA101_ADMISSION_V2.md).

## Absolute RankIC discovery

Use target-benchmark to freeze five local controls independently of the Alpha101 suite.
It supports a fixed 5-, 10- or 20-session open-to-open horizon with a 0.05 validation
RankIC gate, training-only direction, and a fixed transaction cost. The 20-session
registration uses the same chronological train, validation and historical-review dates
as the original profile.

The GLM run accepts an optional training-shortlist manifest. C3 and C5 explain and
register its exact formula and control without spending tokens copying them. The
runner uses the ordinary challenger, defense, chair, C6 ledger, deterministic C7
gates, and C8 audit. A manifest can label a validation-informed development iteration.
The runner preserves that label in the frozen release. Stop-on-target ends exploration
at the first completed batch that retains a passing candidate.

From the repository root:

```bash
uv run research discovery target-benchmark --horizon 20 --data-root PREPARED_DATA --output artifacts/rankic-target-benchmark
uv run research discovery run --data-root PREPARED_DATA --benchmark artifacts/rankic-target-benchmark --training-shortlist configs/discovery-rankic005-20d-regime.json --stop-on-target --output artifacts/discovery/studies/rankic-target-run
uv run research discovery progress --study artifacts/discovery/studies/rankic-target-run
uv run research discovery test --data-root PREPARED_FULLSPAN_DATA --benchmark artifacts/rankic-target-benchmark --study artifacts/discovery/studies/rankic-target-run
```

Cutoff-bounded development feedback may inform later hypotheses. The 2020–2022
window is therefore a development acceptance window. The previously opened
2023–2026 window produces a separate historical review.

### First verified 0.05 candidate

The 20-session regime candidate reached validation RankIC 0.058381 on 715 dated
cross sections with 100% paired coverage. Train direction was positive and train
RankIC was 0.032865. Its matched control reached validation RankIC 0.043143.
At the registered fee the primary portfolio's validation net return was 3.0678%,
compared with 3.9321% for the control. Validation results differ sharply by year,
with RankIC of -0.02040 in 2020, 0.10203 in 2021 and 0.10092 in 2022.

This shortlist followed earlier development diagnostics. The frozen 2023–2026
historical review reached RankIC -0.009449 and net return -2.2522% with 100% coverage.
The research ledger records a passed development target and failed historical review.
C5 inherited the chair-approved pair and recorded source caveats. Eight earlier
model replies were reused after exact request-matching, and the final execution
review used a live GLM request.

## Alpha101 catalogue and source inputs

The catalogue records the 101 source formulas and their publication checksum.
The default observed-input profile provides 42 translations, including alpha029,
subindustry-neutralized alpha048 and sector-neutralized alpha082. The optional
close-adv profile provides 58 translations. Its 16 additional formulas replace the
paper's daily dollar volume with adjusted close multiplied by adjusted volume.
Reports label each approximation and freeze the profile in the benchmark identity.
The `ohlc4-vwap-amount` profile also implements the 43 VWAP-dependent formulas.
It sets each stock's estimated daily VWAP to `(open + high + low + close) / 4`
and estimates daily traded amount as that price times the same day's share volume.
Each `advN` is a complete trailing N-session mean of daily estimated amounts.
Source stock files stay in their supplied units. A missing required OHLC value
propagates through the proxy. Fractional day counts use the paper's floor convention.
All 101 formulas have translations in this profile. The comparison denominator is
the count with usable classifications, successful execution, and comparable
training and validation metrics on the chosen dataset.

From the repository root, build a new suite and freeze the training similarity
limit before passing that directory to `discovery run --benchmark`. The following
PowerShell example uses the five-session policy used for the original 36 baselines.

```powershell
$prices = 'D:\IP-26Fall\data-forward-filled-20261116'
$suite = 'artifacts/alpha101-benchmark-ohlc4-NEW'
.\.venv\Scripts\python.exe -m research_layer discovery benchmark --data-root $prices --data-profile ohlc4-vwap-amount --output $suite
.\.venv\Scripts\python.exe -m research_layer discovery freeze-threshold --benchmark $suite --limit 0.70
.\.venv\Scripts\python.exe -m research_layer discovery compare-study --data-root $prices --benchmark $suite --study artifacts/discovery/studies/study-20261118-v2-001-retry06 --output artifacts/discovery/comparisons/ohlc4-v2-NEW
```

`compare-study` measures validation RankIC for every measured archived candidate
using its saved direction on the selected benchmark data. Reports appear under
**Knowledge & Benchmark → Alpha101 benchmark preparation**. For a 20-session
mining lane, build a separate suite with `--policy` using that lane's dates,
horizon, eligible universe and coverage rules. Supply its evaluation policy
before threshold freeze (set `similarity_limit` to `null`).

Pass `--no-rank-ic-coverage` to include the full formula catalogue and rank
entries with finite training and validation RankIC. The suite records coverage
and valid RankIC days for each factor. An execution failure due to insufficient
tradable signals can retain the phase's RankIC diagnostics with unavailable
portfolio returns. A formula without finite training RankIC has no direction
and appears unranked. Percentiles use the ranked entries.

```powershell
$suite = 'artifacts/alpha101-benchmark-ohlc4-all-NEW'
.\.venv\Scripts\python.exe -m research_layer discovery benchmark --data-root $prices --data-profile ohlc4-vwap-amount --no-rank-ic-coverage --reuse-measurements artifacts/alpha101-benchmark-ohlc4-5d-20261201 --output $suite
.\.venv\Scripts\python.exe -m research_layer discovery freeze-threshold --benchmark $suite --limit 0.70
```

`--reuse-measurements` takes a frozen suite for the same inputs, implementation
and execution policy. It reuses valid measurements and runs the formulas with
missing results. Omit it to evaluate from scratch. Novelty continues to use
training Spearman and its own overlap checks. In the full-catalogue mode, Alpha101
references with insufficient overlap are recorded as unavailable for that
comparison. A candidate needs at least one measurable comparison, and
every measurable comparison must clear the similarity limit.

The security master supplies gsector, gind and gsubind. The join matches PERMNO and
takes the intersection of the classification validity interval and the PERMNO/GVKEY
link interval. Conflicting labels fail the affected classification check. The
benchmark writes classification-coverage.json with dated member-day counts.
The source describes the labels as provisional. Historical label publication
dates and adjusted-price conventions still need supplier confirmation.

All 1,195 individual stock files have OHLCV and market cap. The SPY reference file's
DlyPrcVol divided by DlyVol equals the absolute daily price on all 6,726 reported
nonzero-volume sessions. That field is a close-based dollar-volume measure.
Observed VWAP requires actual traded amount and matching share volume for the
same stock and session. See the [original Alpha101 paper](https://arxiv.org/abs/1601.00991v3)
and the [CRSP field guide](https://www.crsp.org/wp-content/uploads/guides/CRSP_US_Stock_%26_Indexes_Database_Guide_Flat_File_Format_2.0.pdf).

The array interpreter supports trailing reducers, pairwise correlation and covariance,
rank, scale, conditions, signed powers, numeric rank residualization and
indneutralize(x,sector|industry|subindustry). Industry neutralization subtracts
each same-day member group's mean. A missing label leaves the observation missing.
Expressions run through the bounded AST interpreter.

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

### Extended 101-factor benchmark

Select `--data-profile ohlc4-alpha096-flat-zero --no-rank-ic-coverage` to evaluate
alpha096 with a separate, versioned constant-window convention. Its two internal
three-session correlations return zero when both stock histories are complete and
at least one input is constant. Incomplete windows remain missing. Daily
cross-sectional RankIC and direction calibration use the standard evaluators.
The other 100 expressions match the `ohlc4-vwap-amount` suite.

To extend a frozen strict suite on the same snapshot and policy, pass that suite to
`--reuse-measurements` and select a new output directory. Freeze the similarity
threshold on the new directory before running discovery or comparing studies.
The workbench archive selector exposes both conventions.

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

Discovery uses dedicated role prompts. C3 receives the seed, relevant reference
formulas and the previous version's actionable feedback. C4, C3 and C1 share issue
IDs, the exact formula pair and their replies. When C4 records no issue, the runner
archives an empty response without calling C3 again. C1's execution review receives
coverage, primary/control metrics, frozen gate outcomes and the nearest training
reference. The review also receives the shared comparison direction and its
alignment with each independently oriented strategy. C8 ties development feedback
to a case ID and supplies a follow-up question based on the measured outcome.
C3 can cite that case ID in the next proposal. The complete ledgers, comparison
matrix and call records stay in C8.

The runner filters unavailable fields and exact repeats before debate, then checks
the caller's source IDs and C5's exact registration. An indispensable unsupported
requirement stops measurement. C7 uses both legs' coverage, the validation RankIC
percentile and training-only similarity. C1 can retain a candidate after those
checks pass. Two revisions per slot are available for evidenced changes. An invalid
or transiently unavailable role response is archived after bounded retries; the
remaining slots can continue within the shared budget.

In open-ended batches of 15, five ideas record a mechanism, score direction and
calculation idea in `seeds/` before retrieving formula cards or development history.
The other ten use the standard seed. Both groups use the same execution and selection
rules. Each `batch-N.json` records counts by idea source, including how many initial
ideas produced a version that passed the gates and beat its control in the matched
comparison. The count uses one entry per initial idea.

### Paired evidence and early similarity observations

- C3 proposes a shared score direction and a falsification criterion. The C5 plan
  records both along with the change under study. Older proposals and frozen
  registrations without a direction use the primary strategy's training direction.
- C7 calculates matched RankIC in training and validation on dates where both
  correlations are defined. Each day's two signals and forward return are reranked
  on their common stocks. The overall and yearly differences use the same daily
  observations for both formulas. It also compares validation net return and
  turnover using the shared direction and the intersection of available signals
  at signal time. The runner reuses an existing ledger when the mask and
  direction already match. Mining Pipeline shows these differences alongside
  the two independently calibrated portfolios.
- C8 tags development evidence such as redundancy, weaker performance than the
  control, insufficient coverage and concentration in one year. C2 retrieves a
  relevant failure and a relevant positive example by mechanism and horizon.
  Legacy unpaired evidence is tagged as an independent-strategy comparison.
- Before debate, the runner samples up to 64 training dates for behavioral
  similarity. It verifies clear sampled exceedances using the full training
  window and records the matching reference. `novelty-screen.json` reports the
  early flags and the full C7 outcomes. The experiment still runs under its
  registered C7 gates, including exact similarity for borderline and sparse cases.


## Verification on the course dataset

The 2026-11-29 classification audit covered 99.8234% of eligible training member-days
and 99.9976% of validation member-days after warmup. The dated join found no conflicting
labels at those observations. The lowest daily classification coverage was 99.4071%
in training and 99.8020% in validation.

| Input profile | Calculated | Comparable | Coverage exclusions | Missing inputs |
| --- | ---: | ---: | ---: | ---: |
| Observed fields | 42 | 39 | 3 | 59 |
| Close-based ADV sensitivity | 58 | 48 | 10 | 43 |

The December 1 OHLC4 run on `data-forward-filled-20261116` evaluated all 101
formulas under the five-session protocol. It retained 78 comparable baselines
(39 using the OHLC4 proxy), excluded 21 by coverage or usable RankIC dates,
and recorded execution failures for alpha096 and alpha097. All 36 baselines
from the historical suite reproduced their validation RankIC in this run.

All rows shared by the two profiles reproduced the same metrics. The new observed-input
members are alpha029, alpha048 and alpha082. The legacy set of 36 was evaluated on its
own registered snapshot. The new results use the initial coursework files plus the
documented causal-forward-fill preparation. Raw execution failed because scheduled
holdings had missing prices. The prepared snapshot records its imputation provenance;
the resulting returns are historical simulations under that data convention.


The observed suite completed 741 training-only similarity comparisons and was frozen
at the existing 0.70 limit before model generation. The close-adv suite completed
1,128 comparisons and is available as a sensitivity benchmark.

A single-candidate live GLM Flash pilot used eight requests and 9,667 observed tokens.
It completed both registrations and retained one development candidate at validation
RankIC 0.01338 and the 79.49th benchmark percentile. The nearest training similarity
was 0.4462. Its validation return after cost was -1.37%. The control without the
volume term had validation RankIC 0.01905 and return +0.35%, so the registered pair
provided no evidence of incremental value from the volume term. The frozen
2023-01-01 through 2026-09-30 historical review completed for the candidate and all
39 baselines. The candidate's RankIC was 0.00376 at the 33.33rd percentile, below
the frozen 50th-percentile gate. The prior development selection remains recorded.


## Commands

Run from the repository root. Install batch dependencies with:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[discovery,openai]"
```

Prepare a new benchmark in a fresh output directory. Use the documented prepared market
snapshot for end-to-end portfolio checks. See [raw price gaps and source preparation](DATA_REPAIR.md).
Use --data-profile close-adv with a separate output directory for the dollar-volume sensitivity run.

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
.\.venv\Scripts\python.exe -m research_layer discovery run --data-root D:\IP-26Fall\data-forward-filled-20261116 --benchmark artifacts/alpha101-benchmark-20261118-relative-v2 --output artifacts/discovery/studies/study-relative-NEW --model z-ai/glm-5.3-flash --history-index .local/history/index.sqlite3 --memory artifacts/discovery/studies/study-20261118-004/memory
```

GLM 5.3 Flash is the default discovery model and uses the verified HKUST low reasoning setting.
Begin with the same run command and
add --pilot for one initial candidate, at most two revisions, 32 model calls and
125,000 accounted tokens. The full schedule uses three batches of five, up to
500 calls and 1.2 million accounted tokens. Both profiles reserve up to 2,048
output tokens per request and 16,000 input bytes. Inspect study.json for completed
pairs and observed versus charged tokens, results/ for deterministic gates and
release.json for retained candidates. A pilot may finish with zero retained
candidates when their measured performance fails the gates.

Use repeatable --memory PATH_TO_PRIOR_STUDY/memory to import development experience.
Memory excludes test-phase metrics, and current-batch results become searchable in
the next batch. The test command evaluates frozen releases on a separate snapshot.
The previously viewed 2023+ window is labelled historical review for these runs.


When only admission gates change, register a new benchmark identity without recomputing baseline
returns. A different date, cost, coverage or other execution setting is rejected by this command:

```powershell
.\.venv\Scripts\python.exe -m research_layer discovery derive-benchmark --source artifacts/alpha101-benchmark-20261117-v3 --output artifacts/alpha101-benchmark-RELATIVE-NEW --policy configs/alpha101-discovery.json --limit 0.70
```

Frozen numeric caches are reused read-only (same-volume hard links, or byte copies as fallback).
The derived manifest records the parent benchmark hash and `metrics_recomputed=false`.
The current relative-v2 directory already exists; use a fresh output for any later revision.

### Factor storage and knowledge exchange

`tools/run_discovery_campaign.py` defaults to `--storage factors`. It keeps candidate formulas,
training and validation metrics, control comparisons, selection decisions, C8 memory, model
checkpoints and the validation IC observations used by factor reports. The backtest still computes
every trade. The runner skips writing the trade and daily ledgers. Batch selection temporarily uses
candidate signal arrays. The runner records their hashes and releases the arrays after use. An
interrupted run can verify regenerated signals against the archived hashes using the same data
and benchmark. For a study that needs individual trade reconstruction from saved ledgers, use
`--storage full`.

The factor-mode runner writes `factor-knowledge.zip` when it finalizes a study or a stopped
checkpoint. Open `factors.csv` in the ZIP to compare candidate versions, including rejections.
It contains strict benchmark wins and ties, training similarity and train/validation performance.
The ZIP also contains development memory and the benchmark, policy and implementation identifiers.
A later review, if available when exporting, is stored separately from development memory.
Keep the study directory and campaign logs for the web workbench or an exact continuation.
To build a portable knowledge package from an existing study, use a new output path.

```powershell
.\.venv\Scripts\python.exe -m research_layer.factor_archive --study artifacts/discovery/studies/STUDY --output artifacts/discovery/knowledge/STUDY.zip
.\.venv\Scripts\python.exe -m research_layer discovery import-evidence --archive artifacts/discovery/knowledge/STUDY.zip --memory .local/imported-study-memory
```

The original `research-evidence.zip` is also supported for memory exchange.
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

To supervise discovery jobs together on a prepared dataset, use
`research mining run --config configs/mining-stability-20d.json` from the repository root.
The example refers to local artifacts from the original campaign. Point the configuration at
your prepared development and review data, frozen benchmarks and any available development
memory. Set a fresh campaign name for each search. Each lane uses its own theme, call budget,
token budget and research archive. Mining Pipeline shows each lane's state and recorded debate.

Parallel lanes check the 429-character limit on the primary and control formulas before debate
and execution. The supervisor reviews frozen candidates on the later dataset and promotes only
those that clear the frozen gates, retain at least half their positive validation RankIC and have
positive net returns. Promotion generates the same Factor Report used by the Factors page from
the recorded C6/C7 metrics and ledgers. The 2023–2026 window is marked as historical review.

A fixed `training_shortlist` is screened for coverage, validation RankIC, benchmark percentile
and training novelty before the first model call. Screening decisions are archived in
`prescreen.json`. Lanes without eligible candidates finish before connecting to the model.
A discretionary admission lane
must declare `reviewed_rank_ic_floor` and use matching frozen validation and later-window gates.
The report records the reviewed floor, and the positive-return and RankIC-retention checks still
apply. A benchmark can specify a point-in-time `market_cap_min_rank`. A factor evaluated in this
subset has a distinct identity and uses benchmark and review evidence from the same subset.

The adaptive operators use the same next-open entry and open-to-open holding period as the
paired evaluation. For a signal on session `s`, its outcome is available on `s + horizon + 1`.
`ic_weight` uses a clipped trailing RankIC to weight a centered rank. `rolling_ridge` fits
three centered ranks on trailing settled outcomes with a fixed ridge penalty. Both support
5-, 10- and 20-session label horizons and trailing windows of 20 to 135 sessions.
Reports preserve engine provenance so the library can validate each formula with its original DSL.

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
wins and ties are separate. The original historical denominator is 36 comparable implementations, not all 101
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
