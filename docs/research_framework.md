# Research framework upgrade (supervised)

## Objective

Find a factor with **train RankIC ≥ 0.05** and **validation RankIC ≥ 0.03** on 2000–2019 /
2020–2022, and make the debate/search loop autonomously improve its expressions.

## Debate loop changes

- One active hypothesis per C3; rounds are an exploration budget.
- C3 and C4 receive sandbox train/validation RankIC and ICIR each round.
- A target miss is raised by C4 as a blocking performance gap (`PERF-GAP-*`); C1 cannot advance
  below the target.
- Metric feedback contains:
  - `frontier`: best expressions seen across rounds and their metrics;
  - `incumbent`: best-so-far expression;
  - `search_probes`: current-round candidates, including indicator/composite variants.
- C3 must adopt or mutate the incumbent when its current train IC is lower.
- Shared packet limitations are C5/C7 test requirements, not a reason to terminate every debate.

## DSL operators ported from `trade/research`

Field and arithmetic base: `close/open/high/low/volume/market_cap`, `+ - * /`, unary minus.

Rolling/composite operators:

- `mean(expr,n)`, `std(expr,n)`, `max(expr,n)`, `min(expr,n)`
- `delay(expr,n)`, `return(field,n)`
- `rank(expr)`, `neutralize(expr, control_expr)`
- `where(condition, value, otherwise)`, comparisons `> >= < <=`
- `clip(expr, low, high)`, `abs`, `sign`, `log1p`, `sqrt`
- `ts_rank(expr,n)`, `ts_zscore(expr,n)`, `ewm(expr, span)`
- `rsi(close,n)`, `boll(close,n,k,part)`, `boll_pctb(close,n,k)`
- `skew(expr,n)`, `kurt(expr,n)`, `corr(expr_a,expr_b,n)`
- `kdj(high,low,close,n,part)`, `macd(close,fast,slow,signal,part)`

The development evaluator now supports these while preserving the Python reference evaluator for
basic factors.

## Experiment log

| search | best train | best validation | target |
|---|---:|---:|---|
| hand-picked train-strong composites | 0.0396 | 0.0293 | miss |
| 10-feature cross-sectional fit | 0.0340 | 0.0070 | miss |
| pair products/sums (272 formulas) | 0.0386 | 0.0220 | miss |
| evolutionary search (249 formulas) | 0.0409 | 0.0361 | miss |
| 5-round debate, one H (probe-aware) | 0.0372 | 0.0237 | miss |
| reference Quiet Reversal + Low Volatility | 0.0141 | 0.0278 | miss |
| reference Smoothed KDJ Recovery | -0.0152 | 0.0108 | miss |
| reference Trend Pullback + Stable Turnover | 0.0182 | 0.0251 | miss |
| corrected short-horizon momentum confirmation | 0.0072 | 0.0016 | miss |
| skew/kurt/corr single signals | 0.0077 | -0.0261 | miss |

## Current diagnosis

The framework now explores genuinely different expressions, but no expression in the current
OHLCV/market-cap space reaches train 0.05. The next iteration should:

1. enforce incumbent-guided C3 revisions (done in prompt);
2. add an automatic branch/portfolio controller so a bad revision does not erase the incumbent;
3. test whether the target can be reached with additional fields from the reference library
   (float shares/turnover, amount, fundamentals) rather than weakening the threshold.

The goal remains active; this document is an evidence checkpoint, not a target-met claim.
