# Real-data gap review and fixed-factor recheck

## Real DeepSeek workflow completed, 2026-11-16

The verified real-model job is **`job-a6400271f58ecf6d8e4cb3ef`**, using HKUST
`deepseek/deepseek-v4-flash-0731`. All C1–C8 stages executed, with 12 successful model calls
and one automatically retried response. Both C6 samples and C7 completed; C1 stopped with
`insufficient_evidence`: RankIC gates were not met and a separately registered dollar-volume
adjustment robustness check remains unexecuted. C8 exported the package and history was indexed.
See the [Chinese run report](../artifacts/hkust-live-verified/verification-job-a6400271f58ecf6d8e4cb3ef/RESULT.md).

The run also corrected formal-feedback scope, explicit registration of unsupported C5 tests,
and preservation of canonical user constraints. Failed preliminary attempts remain archived.
The final run's source and per-call prompt hashes, package imports, HTTP download and full
sample coverage were independently verified.

## Current runnable dataset: forward fill, 2026-11-16

The user selected same-column, past-observation forward fill to complete the workflow.
The current dataset is **`D:\IP-26Fall\data-forward-filled-20261116`**; its frozen snapshot is
`data-3ac49f1e6a3bc7f037892b0b61b44fbcffd03d07d5c9fc58fa96ff09cffcd553`.
It extends public-source v4 with causal fills, including factor history and holding tails.
Original nonmissing observations and post-cutoff rows are preserved. Processing metadata is
part of the frozen source manifest and C8 package; history entries use `workflow_integration`.

The unchanged five-day reversal factor `rank(-return(close,5))` completed C6 training,
C6 validation and C7 assessment. Readiness is `ready`, with zero coverage gaps.

| Metric | Train | Validation |
| --- | ---: | ---: |
| Daily observations | 5,010 | 736 |
| Mean RankIC | 0.015270 | 0.022631 |
| ICIR | 0.099887 | 0.099983 |
| Net return | 29.4329% | 1.5499% |
| Sharpe | 0.587939 | 0.189264 |
| Maximum drawdown | 4.0968% | 5.3378% |
| Mean daily turnover | 6.9738% | 6.8974% |

Artifacts are under `artifacts/forward-filled-20261116/`: `preparation/` contains the fill log
and snapshot lineage; `fixed-engineering/` contains outcomes, metrics and
`engineering-package.zip`. This fixed-plan check did not call a model or use holdout data.

Start the workbench with the processed dataset:

```powershell
.\.venv\Scripts\python.exe -m research_layer serve --data-root D:\IP-26Fall\data-forward-filled-20261116 --runs artifacts/hkust-live-verified/runs --port 8772
```

In **Full workflow**, select **Local data · Scripted roles · No API** to exercise C1–C8 without
model charges. The **HKUST** option uses the configured school model on the same dataset.

Verified workbench job: `job-2bb60430460facaae92cd8db`. All eight stages executed across
three cycles, including six complete C6 backtests, three C7 assessments, two C1-requested
revisions and the final stop at `cycle_limit`. Metric gates were not met; execution did not fail.
All three C8 packages were exported; an HTTP package download matched the local SHA-256.
Nine execution/assessment records were verified in the unified history index.
`artifacts/forward-filled-20261116/workflow-verification.json` records the final evidence.

Verification: 312 Python tests passed, eight skipped; one existing Windows-only failure remains
in `test_local_key_round_trip`, whose POSIX `0600` mode assertion does not hold on Windows.
After the final trace/schema updates, all 16 workflow web/trace tests and both store CLI tests
passed. Ruff, TypeScript checking and the frontend build passed. The independent data check
verified 47,348,061 existing nonempty cells and 662,315 unchanged post-cutoff rows, causal
dates for all fills, and repeat-import idempotency for the fixed-factor package.

## Latest continuation: WIKI archive and corroborated opens

The latest public-observation-only dataset is **`D:\IP-26Fall\data-public-repaired-20261116-v4`**.
It adds 71 observed opening prices to v2: 47 from a frozen public Quandl WIKI archive and
24 from observations corroborated by both WIKI and the previously cached Yahoo source.
The original teacher dataset remains unchanged; existing nonmissing cells and holdout values
have not been replaced. Cumulative original-gap counts are:

| Item | Original | Remaining | Patched |
| --- | ---: | ---: | ---: |
| Missing open | 4,963 | 60 | 4,903 |
| Missing row | 141 | 138 | 3 |
| Total | 5,104 | 198 | 4,906 |

Evidence is under `artifacts/public-data-repair-20261116-continuation/`:

- `sources/quandl-wiki.zip`: publicly downloadable 15.4-million-row archive, with SHA-256 recorded.
- `wiki/`: only requested security/date windows, native raw/adjusted fields, source hashes and metadata.
- `wiki-application/`: 47 patches and v2-to-v3 snapshot lineage.
- `consensus-application/`: 24 corroborated patches, unresolved rows and v3-to-v4 lineage.
- `wayback/`: per-security snapshot queries and recovery attempts. A Yahoo CSV archive was reachable
  as a separate probe, but the 38 remaining-symbol queries recovered no covering price CSV.
- `finzdata/`: an additional public 2008-2009 sample. ROH failed overlap checks and was not applied.
- `market-events/`: official NBL/USW event evidence; no invented equity price rows.
- `fixed-engineering-v4/`: latest unchanged-plan C6/C7 recheck and C8 package.

The public WIKI archive was obtained from
[the dataset uploader's archive](https://www.kaggle.com/datasets/marketneutral/quandl-wiki-prices-us-equites)
without credentials. `tools/fetch_wiki_archive.py` hashes the ZIP and streams the CSV, extracting
only the needed windows; no third-party code from the dataset is executed.
`tools/fetch_wayback_prices.py` records public Internet Archive availability and CSV recovery attempts.

For the 24 corroborated opens, the normal single-source H/L consistency check had failed.
Both sources must separately pass historical overlap checks; their observed opens, converted into
local price units, must agree within 1 bp, with positive observed volume and the chosen open inside
the existing local bar range. The original H/L discrepancy is retained in the audit rather than
silently ignored. This rule does not synthesize an open, average disagreeing prices, or replace
an existing nonmissing cell. It is explicitly versioned as `yahoo-cross-source-v2+two-source-open`.

The v4 snapshot is `data-b342cdf84ce690731dc9f2ad21b9b60e96719287df1dd74235d3e1cc7bcf32b2`.
Root snapshot lineage remains bound to the original teacher files. The same fixed factor still
stops at USW / 2000-07-03 and NBL / 2020-10-05; C7 remains invalid. The Nasdaq notice proves that
NBL has no tradable opening price on the latter date, despite still being an index constituent.
See [the pending market-event protocol proposal](MARKET_EVENTS_PROPOSAL.md). No valuation assumption
from that proposal has been activated.

## Earlier public-source supplementation, 2026-11-16

The keyless Yahoo chart endpoint returned historical equity data for 50 of the 160 mapped
symbols; 110 returned unavailable/not-found responses. No account or API key was used.
The Stooq CSV endpoints returned browser-verification HTML, and the Nasdaq sample query
returned zero records for 2000-2004. These responses are retained as evidence, not parsed as prices.

The current mixed-source engineering copy is `D:\IP-26Fall\data-public-repaired-20261116-v2`.
The original teacher dataset remains unchanged. The v2 result is:

| Coverage item | Before | After | Patched |
| --- | ---: | ---: | ---: |
| Missing open | 4,963 | 131 | 4,832 |
| Missing daily row | 141 | 138 | 3 |
| Total original gaps | 5,104 | 269 | 4,835 |

Artifacts: `artifacts/public-data-repair-20261116/application-v2/summary.json`,
`patches.csv`, `unresolved.csv`, `asset-checks.json`, and the raw responses in `yahoo/`.
The original snapshot is `data-4eedfdc47e065e3f24954a64a8c896094e52090d2518490e90b52eb966093afc`;
the v2 copy is `data-887affa85c09b30819bc80e2a734ca3122016844480ab00a6bef252377fde244`.

### Conversion and matching rules

Code: `src/execution_layer/public_repair.py`, with the full versioned policy stored in each
repair summary. Queries are bounded by the original research cutoff; holdout values are excluded.
Metadata must identify a USD equity with the requested symbol. Historical ticker mappings are
not authenticated; price overlap is an empirical identity check, not proof of a PERMNO mapping.

- A minimum of 20 paired observations is required. V2 checks high/low/close bar ratios,
  adjusted-close return correlation or tightly matching typical return differences, and records
  existing-open agreement separately. Individual target bars must pass additional checks.
- Missing opens use `Yahoo_Open * Local_Adj_Close / Yahoo_Close` for the same date, after
  matching high/low ratios and checking the converted open against the original bar range.
  This converts source units; it does not estimate an open from a previous close.
- A missing row requires an actual Yahoo OHLC observation and observed positive volume,
  two nearby original-data anchors with consistent adjusted-price scales, and a source
  adjustment-factor check. No price extrapolation beyond available anchors is used.
- A row's market cap is left missing; volume is supplied only if nearby volume scales agree.
  Thus basic open/close coverage is not certification of every input for future formulas.
- Existing nonmissing observations and membership are retained. Vendor opening-trade
  definitions can differ. This is a documented Yahoo/teacher-data mixture; the teacher's
  adjustment methodology remains unaudited.

The v1 trial required existing-open agreement as an asset-wide gate and patched 4,106 gaps.
Inspection showed opening-definition disagreements even where high/low/close series matched.
V2 therefore separates empirical security matching from opening-price comparison. V1 artifacts
and its separate dataset remain available; no factor metric or backtest performance was used to
choose these data-validation rules. Every v2 target still passes its individual price checks.

### Reproduce the public-data workflow

These tools use the existing environment's `httpx` (available with the OpenAI/provider extra).
They fetch source evidence, create a new dataset copy, and preserve both source and patch hashes:

```powershell
.\.venv\Scripts\python.exe tools/fetch_public_repair_data.py --requests artifacts/data-repair-request-20261116/source-query-ranges.csv --mapping D:\IP-26Fall\data\permno_to_ticker_mapping.csv --cutoff 2022-12-01 --output artifacts/public-data-repair-next/yahoo
.\.venv\Scripts\python.exe -m execution_layer.public_repair --data-root D:\IP-26Fall\data --report artifacts/readiness-gate-real-20261116/readiness/report.json --cache artifacts/public-data-repair-next/yahoo --dataset D:\IP-26Fall\data-public-repaired-next --output artifacts/public-data-repair-next/application --policy v2
```

Source and report paths above refer to local artifacts. Supply the matching readiness report
and original source on another machine. The fetcher caches source responses, paces requests,
and stops new requests after a 429; no credentials or attempts to bypass browser verification.
The patcher refuses an existing output dataset or one located within the original source.

The fixed `rank(-return(close,5))` plan was rerun without changing factor parameters, samples,
membership or transaction costs. Outputs are in `artifacts/public-data-repair-20261116/fixed-engineering-v2/`.
Its repair provenance is attached to C8 and bound to the new content snapshot. It remains an
engineering exercise without C1-C5 research qualification. Train stopped at s66122 / 2000-07-03;
validation still lacks s61815 / 2020-10-05. C7 remains invalid; partial curves must not be reported
as valid performance metrics. The remaining source gaps are listed explicitly rather than
filled with estimated prices or removed assets.

## Initial review before public-source supplementation

The teacher-provided CSV inputs and original ZIP contain identical bytes for all 1,198
execution inputs (1,195 security price files, calendar, membership and classification).
No source prices or membership dates have been changed. The upstream vendor and
adjustment formula remain unconfirmed; PERMNO identifiers suggest CRSP but do not prove it.

Coverage gaps through the research cutoff, 2022-12-01:

| Item | Count | Required evidence |
| --- | ---: | --- |
| Missing open on an existing row | 4,963 | Original opening prices and adjustment method |
| Missing row inside observed history | 13 | Original daily observations or documented non-trading status |
| Missing row after last observed price | 128 | Listing/delisting events, corporate actions and index membership endpoints |

Of the missing opens, 4,790 belong to PERMNOs 12570, 43123, 64995, 69032 and 66157,
ending on 2004-01-20. These patterns do not establish the reason for the gaps.
Boundary classifications must not be used to truncate membership to the last available price.

Artifacts are under `artifacts/data-repair-request-20261116/`:

- `summary.json`: snapshot, gap categories, archive comparison and file hashes.
- `source-query-ranges.csv`: the 160 PERMNOs and requested date ranges.
- `permnos.txt`: identifiers for a vendor query; no ticker-only matching.
- `gap-review.csv`: every missing item, adjacent observation dates and relevant membership intervals.
- `missing-open-blocks.csv`: missing-open counts and endpoints by security.

## Obtaining source evidence

Ask the instructor to confirm the upstream vendor, data vintage, export script and exact
`Adj_*` calculations, including corporate-action and price-adjustment conventions. An
authoritative correction export should include PERMNO/date, original OHLCV, shares or
market-cap basis, adjustment factors, dated security identities, and delisting/corporate-action
events where relevant. Include neighboring valid observations to reconcile the scales.
If a requested security/date did not trade, request the evidence instead of a made-up OHLC row.

Official channels checked:

- [CRSP US Stock Databases](https://indexes.morningstar.com/research-data-products/crsp-us-stock-databases):
  daily/monthly history, corporate actions and active/inactive securities; licensed access.
- [CRSP via WRDS](https://wrds-www.wharton.upenn.edu/pages/about/data-vendors/center-for-research-in-security-prices-crsp/):
  access depends on the institution's subscription and account permissions.
- [HKUST Library](https://library.hkust.edu.hk/): use its Databases entry and search CRSP/WRDS.
  The current student's access to CRSP has not been verified.
- [Nasdaq public historical data](https://www.nasdaq.com/market-activity/quotes/historical):
  up to ten years, insufficient for the principal 2000-2004 gaps.

Prices downloaded from a different vendor are comparison evidence until dated identifiers,
trading-session definitions and adjustment conventions are reconciled. Do not append another
vendor's adjusted open directly to the supplied adjusted close. A coherent replacement data
set is a separate source version, not an invisible correction. Keep the original data immutable.

Suggested request to the instructor (draft only; not sent):

> Could you confirm the original vendor, data version and export/adjustment code for the
> supplied OHLCVolumeMktCap files? Our train/validation audit found 4,963 missing opens,
> 13 interior missing daily rows and 128 requested dates after the last observed security
> price. We have a PERMNO/date request list. Could you provide the original observations
> and adjustment factors, or clarify non-trading/delisting events and membership end-date
> conventions? We will retain the original files and record any verified corrections separately.

## Repeat the diagnosis

Run from the repository root; output directories must be new and outside the source data:

```powershell
.\.venv\Scripts\python.exe -m execution_layer.repair_request --data-root D:\IP-26Fall\data --report artifacts/readiness-gate-real-20261116/readiness/report.json --archive D:\IP-26Fall\data-20261031T112648Z-1-001.zip --output artifacts/data-repair-request-next
```

This verifies the frozen input identity and report/gap hashes, then creates a request packet.
It does not fetch data, fabricate observations, change the source or infer corrected endpoints.

## Rerun the fixed engineering plan

`tools/recheck_fixed_factor.py` preserves the baseline formula, parameters and samples, freezes
the selected source, checks readiness, and normally stops before C6 if blocked. Once a verified
corrected data root is available, run:

```powershell
$commit = git rev-parse HEAD
.\.venv\Scripts\python.exe tools/recheck_fixed_factor.py --plan artifacts/hkust-live-verified/fixed-engineering-exercise/plan.json --data-root D:\IP-26Fall\data-repaired --source-kind market --output artifacts/fixed-engineering-recheck-next --code-commit $commit --code-state dirty
```

`data-repaired` above is an example of a future verified source directory; it has not been
created by the diagnosis. The baseline plan is a local artifact, not a tracked example.
Use the actual plan and corrected data paths. A changed source creates a new content snapshot.
No model call or holdout evaluation occurs. Execution results, C7 assessment, C8 package and
history-index refresh are saved when execution runs. C7 completion means engineering evidence
was evaluated; it does not mean its metric gates passed or the manual plan gained C1-C5 qualification.

An explicit `--diagnose-blocked-data` flag is available for reproducing C6 data errors. It does
not relax execution checks or permit research acceptance. This diagnostic was run against the
unchanged source in `artifacts/fixed-engineering-recheck-20261116/`:

- Train C6 failed at s43123 / 2000-02-09: missing required open.
- Validation C6 failed at s61815 / 2020-10-05: missing required open/row.
- C7 returned `DATA_QUALITY_FAILED`; incomplete curves are not valid performance metrics.
- The three failure outcomes were indexed, and the exported package passed import and repeat-import.

At this initial stage no data had been repaired. The newer public-source result is documented
at the top of this file. Reliable prices for the remaining gaps and methodology evidence are
still outstanding; the complete original-sample backtest has not passed.
