# Debate and benchmark review

Source: `runs/bench-flash-08` (8 seeds, all-flash C4, 8/8 hit rate, ~$0.023). 26 issues were
raised across the eight reports. Counts below are descriptive, not significance tests.

## Issue categories

| category | issues |
| --- | --- |
| statistical | 6 |
| cost | 6 |
| economic | 5 |
| selection | 4 |
| data | 3 |
| leakage | 2 |

## Recurring themes

Keyword matches overlap because one issue often combines several defects.

| theme | issues mentioning |
| --- | --- |
| horizon / holding-period specification | 19 |
| size / liquidity / bid-ask confound | 12 |
| costs / turnover | 10 |
| price adjustment / corporate actions | 9 |
| overlapping labels / serial dependence | 8 |
| point-in-time membership / delisting | 5 |
| multiple testing / trial search | 4 |

The repeated pattern is not a missing model capability. C4 already finds these defects. The
bottleneck is that each candidate rediscovers the same packet-wide gaps (adjusted prices,
membership vintages, delisting, costs, benchmark schema) and that the horizon/overlap
specification is left implicit.

## Landed changes

1. **Data preflight** (`src/research_layer/preflight.py`): deterministic flags for adjusted
   prices, membership endpoints, delisting, cost fields, benchmark schema, post-cutoff rows and
   provisional sector classifications. C4 and C1 receive `data_readiness`; C4 is told not to
   rediscover a shared gap as a new issue, only to raise it when the candidate depends on it.
2. **Data-blocker rule** (already in `orchestrator.py`): a `data` blocking issue that survives a
   revision without a formula change forces reject or narrowing.
3. **Horizon tiers**: `short=5`, `medium=10`, `long=20` trading days. C3 must choose one; C4 can
   raise a `horizon` issue; C1 requires a tier + holding change, not prose.
4. **Neutralization in the DSL**: `neutralize(expr, market_cap)` for size and
   `neutralize(expr, industry|sector)` for point-in-time classification groups; they can nest.
   Industry/sector intervals come from `security_master_with_provisional_classifications.csv`
   (`indfrom`/`indthru`), so the control is PIT rather than today's map.
5. **Overlap gate**: C5 plans must include a serial-dependence/overlapping-label test
   (overlap purge, HAC/Newey-West, autocorrelation or block bootstrap).
6. **Benchmark aggregation**: `tools/benchmark_common.py` reproduces the tables above for any
   benchmark JSON; future reports can be compared on the same categories.

## Remaining gaps

- The same common issue is still duplicated per candidate in the ledger. A shared, run-level
  issue registry (one ruling applying to all candidates) would remove that ratchet.
- Cost fields are absent from the packet, so cost realism cannot be audited; only external
  scenarios are possible.
- The sandbox reports daily overlapping rank IC even when the rebalance interval is shorter than
  the holding period; a non-overlapping block mode would align the reference metric with the
  plan's primary test.
- Industry classifications are provisional and their revision history is unaudited; PIT
  intervals reduce, but do not eliminate, look-ahead risk.
