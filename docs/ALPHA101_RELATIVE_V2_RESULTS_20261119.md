# Relative-quality factor discovery results

Study: `study-20261118-v2-001-retry06`. Complete candidate list was frozen before opening the historical review.

3 batches × 5 initial candidates; at most 2 revisions per initial candidate. 33 proposal versions, 16 measured primary/control pairs and 7 development-selected factors.

Provider/model: HKUST `deepseek/deepseek-v4-flash-0731`. 206 actual API attempts, 191 calls passed structured-output validation; 546 replay records are excluded from new API usage.

Admission: validation benchmark percentile ≥ 50 and maximum training similarity < 0.70, plus executable design, common coverage and C1/batch selection. There is no absolute RankIC floor or positive-net-return requirement. Net return still includes 1 bps one-way actual-notional cost.

Strict wins compare mean RankIC with the 36 comparable Alpha101 implementations under the same data and execution protocol. The other 65 formulas are not in the denominator. Percentile = 100 × (strict wins + 0.5 × ties) / 36. All tables are ordered by validation RankIC; historical-review performance does not change admission or ranking.

Training: 2000-01-01 to 2019-12-01; validation: 2020-01-01 to 2022-12-01; historical review: 2023-01-01 to 2026-09-30. The 2023+ window was previously inspected and is not a new independent holdout.

Portfolio: top/bottom stock deciles, 10% NAV long and 10% NAV short, five-day rebalancing, train-frozen direction and next-open execution.

Similarity is the training-period mean daily absolute cross-sectional Spearman correlation. Its displayed maximum is over the reference set at the version's evaluation. Batch selection separately checks within-batch redundancy.

## Development-selected factors

| Factor | Theme | Validation RankIC | Alpha101 beaten | Percentile | Net return | Sharpe | Max drawdown | Maximum training similarity |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| b1-c2-r1 | Directional range expansion relative to trailing average | 0.021482 | 35/36 (0 ties) | 97.22 | 1.4232% | 0.269 | 2.6611% | 0.6581 |
| b1-c3-r1 | Volume-weighted open-to-open momentum | 0.017276 | 31/36 (0 ties) | 86.11 | 2.4981% | 0.300 | 4.4115% | 0.6381 |
| b2-c2-r3 | Extreme-price volume imbalance: heavy volume at a five-session high versus at a five-session low, normalized by total window volume, as a proxy for persistent same-side order flow. | 0.012613 | 26/36 (0 ties) | 72.22 | 1.7569% | 0.307 | 2.9984% | 0.2224 |
| b2-c5-r2 | Volume–range correlation: participation-backed range expansion predicts short-term continuation, thin-range moves predict reversal. | 0.012457 | 26/36 (0 ties) | 72.22 | 2.6483% | 0.722 | 1.1430% | 0.4009 |
| b2-c1-r1 | volume-weighted close-location accumulation/distribution | 0.011646 | 22/36 (0 ties) | 61.11 | -1.5599% | -0.188 | 6.5217% | 0.2251 |
| b2-c3-r2 | Volume‑weighted close‑location accumulation/distribution: heavy‑volume sessions that close near the top of their range signal persistent institutional buying pressure that continues into the next week. | 0.009974 | 19/36 (0 ties) | 52.78 | -0.6593% | -0.108 | 2.8173% | 0.6348 |
| b2-c4-r3 | Overnight-vs-intraday decomposition of weekly price move | 0.009201 | 19/36 (0 ties) | 52.78 | 1.7493% | 0.537 | 1.5384% | 0.3032 |

## Historical review of all frozen candidates

Review marks: {"not_qualified": 5, "qualified": 2}. Development identities are preserved.

| Factor | RankIC | Alpha101 beaten | Percentile | Net return | Sharpe | Max drawdown | Review mark |
| --- | ---: | --- | ---: | ---: | ---: | ---: | --- |
| b1-c2-r1 | 0.008726 | 23/36 (0 ties) | 63.89 | 1.3901% | 0.248 | 2.3320% | qualified |
| b1-c3-r1 | 0.009049 | 23/36 (0 ties) | 63.89 | -0.8088% | -0.098 | 3.3389% | qualified |
| b2-c2-r3 | -0.011975 | 0/36 (0 ties) | 0.00 | -3.0802% | -0.565 | 5.1064% | not_qualified |
| b2-c5-r2 | 0.005591 | 13/36 (0 ties) | 36.11 | 0.6759% | 0.171 | 1.5011% | not_qualified |
| b2-c1-r1 | 0.001815 | 5/36 (0 ties) | 13.89 | -5.7791% | -0.903 | 7.5904% | not_qualified |
| b2-c3-r2 | 0.003081 | 8/36 (0 ties) | 22.22 | -1.8804% | -0.352 | 2.7360% | not_qualified |
| b2-c4-r3 | 0.001630 | 5/36 (0 ties) | 13.89 | -0.3986% | -0.100 | 2.8957% | not_qualified |

## b1-c2-r1: Directional range expansion relative to trailing average

Each trading day t, define the intraday range R_t = high-low and its ex-ante benchmark B_t = delay(mean(high-low,5),1): the trailing five-session mean range computed through the prior session, so the denominator excludes the current session by construction (C4-1 fix). The directional range-expansion score for day t is sign(close-open)*R_t/(B_t+1e-9). A session closing above its open with a range above its own prior five-session baseline adds positive pressure; a session closing below its open adds negative pressure; a flat session (close==open) contributes exactly zero because sign(0)=0. The candidate sums the raw directional scores over five sessions and applies one cross-sectional rank, so magnitude (R/B) and direction (sign) are combined before ranking; this is the directional asymmetry the seed hypothesizes carries continuation. Hypothesis: over the next five-day open-to-open window, stocks with sustained directional range expansion keep trending because intensifying price discovery in the direction of the move spills forward, while symmetric range magnitude alone (the control) carries little predictive content. Falsification of the mechanism: non-positive RankIC or non-monotone decile spread of the candidate on the five-day label; the seed additionally conditions the relation on size neutralization, treated here as a robustness check, not a gate, because the mechanism is pure intraday price structure and the expression deliberately omits market_cap. Retrieved alpha020 (-rank(open-delay(high,1))*rank(open-delay(close,1))*rank(open-delay(low,1))) is the opposite family: it negatively scores gaps relative to prior extremes (reversal), whereas this candidate posits continuation after expanding-range directional sessions; alpha020's descriptive train RankIC 0.00607 and net return 0.05323 apply only to its exact registered expression and serve as a falsification anchor, not evidence for this signal. Alpha022 (correlation(high,volume,5) family) shows intraday-range-related statistics carry weak relations but uses volume, which the candidate deliberately omits. Per the feedback-scope rule, none of these archived metrics transfer to this materially changed, untested signal.

Registered primary:

```text
rank(sum(sign(close-open)*(high-low)/(delay(mean(high-low,5),1)+1e-9),5))
```

Registered control:

```text
rank(sum(abs(sign(close-open))*(high-low)/(delay(mean(high-low,5),1)+1e-9),5))
```

Direction: -1; source references: alpha020, alpha022; nearest training reference: history-ec55dd34cb2e477b.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.004881 | 0.004806 | 0.0466 | 0.0420 | 2.0389% | 0.084 | 5.7072% | 6.8696% | 9/36 (0 ties) | 25.00 |
| validation | 0.019807 | 0.021482 | 0.1232 | 0.1265 | 1.4232% | 0.269 | 2.6611% | 7.1853% | 35/36 (0 ties) | 97.22 |
| historical review | 0.007121 | 0.008726 | 0.0548 | 0.0623 | 1.3901% | 0.248 | 2.3320% | 7.2694% | 23/36 (0 ties) | 63.89 |

Historical-review mark: `qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha001, alpha002, alpha003, alpha004, alpha006, alpha008, alpha009, alpha010, alpha012, alpha013, alpha014, alpha016, alpha018, alpha019, alpha020, alpha022, alpha023, alpha024, alpha030, alpha033, alpha034, alpha035, alpha037, alpha040, alpha044, alpha045, alpha046, alpha049, alpha051, alpha052, alpha054, alpha055, alpha056, alpha060, alpha101.
Strictly beaten in test: alpha002, alpha003, alpha006, alpha008, alpha009, alpha010, alpha012, alpha013, alpha014, alpha016, alpha018, alpha020, alpha022, alpha033, alpha034, alpha040, alpha044, alpha045, alpha046, alpha054, alpha055, alpha060, alpha101.

Control validation RankIC: 0.011665; net return: -0.7277%. A paired descriptive comparison does not establish a causal mechanism.

## b1-c3-r1: Volume-weighted open-to-open momentum

DETERMINISTIC SPEC. On each signal date, using information available at the prior close (signal lag 1, no lookahead): for each of the five sessions immediately before the signal date, compute the one-session open-to-open return ret(open,1) = open_t/open_{t-1} - 1 and multiply it by that session's volume. The raw signal is the volume-weighted average of the trailing five open-to-open returns, S = sum(volume*ret(open,1),5)/sum(volume,5). A where guard maps the degenerate zero-total-volume case (halt, missing data, non-finite input) to 0 before ranking; the guard is the sole source of zeros, and no sparse-window override is used. Ties in the cross-sectional rank resolve by the standard average-rank convention, so the expression is fully deterministic. The factor is rank(S): stocks with the highest volume-weighted open-to-open momentum receive the most positive signal values.

MECHANISM (hypothesis, untested). Open-to-open returns isolate the overnight/opening-print component of daily price action, the first venue where informed order flow reveals itself in the daily cycle. Weighting each session's open-to-open move by that session's volume marks up high-participation sessions, where the print is more likely to reflect genuine conviction flow, and marks down low-volume sessions, where the move is more likely to reflect microstructure noise or a small-order stale-quote flicker. The hypothesis is continuation: a positive volume-weighted five-day open-to-open momentum indicates recent appreciation attained on volumetrically heavy sessions, and the same informed-flow pressure persists into the next five-day open-to-open return window; a negative value predicts the mirror. The volume-weighting is the distinctive element: it separates the signal from a plain trailing open-to-open average, which weights a noisy low-volume session equally with a high-conviction heavy session. This is a research interpretation; no measured metrics are claimed.

Registered primary:

```text
rank(where(sum(volume,5)>0, sum(volume * ret(open,1), 5) / sum(volume, 5), 0))
```

Registered control:

```text
rank(where(sum(volume,5)>0, mean(ret(open,1), 5), 0))
```

Direction: -1; source references: alpha052, alpha008; nearest training reference: alpha004.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.011780 | 0.012141 | 0.0844 | 0.0823 | 13.6827% | 0.326 | 4.5190% | 6.5434% | 31/36 (0 ties) | 86.11 |
| validation | 0.015904 | 0.017276 | 0.0765 | 0.0803 | 2.4981% | 0.300 | 4.4115% | 6.8988% | 31/36 (0 ties) | 86.11 |
| historical review | 0.006282 | 0.009049 | 0.0412 | 0.0564 | -0.8088% | -0.098 | 3.3389% | 6.8371% | 23/36 (0 ties) | 63.89 |

Historical-review mark: `qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha001, alpha002, alpha003, alpha006, alpha008, alpha009, alpha010, alpha012, alpha013, alpha014, alpha016, alpha019, alpha020, alpha022, alpha023, alpha024, alpha034, alpha035, alpha037, alpha040, alpha044, alpha045, alpha046, alpha049, alpha051, alpha052, alpha054, alpha055, alpha056, alpha060, alpha101.
Strictly beaten in test: alpha002, alpha003, alpha006, alpha008, alpha009, alpha010, alpha012, alpha013, alpha014, alpha016, alpha018, alpha020, alpha022, alpha033, alpha034, alpha040, alpha044, alpha045, alpha046, alpha054, alpha055, alpha060, alpha101.

Control validation RankIC: 0.016130; net return: 1.6745%. A paired descriptive comparison does not establish a causal mechanism.

## b2-c2-r3: Extreme-price volume imbalance: heavy volume at a five-session high versus at a five-session low, normalized by total window volume, as a proxy for persistent same-side order flow.

Deterministic spec (revised construction per C1 diagnosis of r2 redundancy). On each signal date (signal lag 1, 252-session warmup), using trailing sessions t-9..t: flag a session d as a trailing-10 high when high_d == ts_max(high,10)_d and as a trailing-10 low when low_d == ts_min(low,10)_d. Dollar volume is proxied by volume*close. Each extreme session's dollar volume is weighted by the session's close-to-close return relative to the trailing-10 mean of that return: w_d = ret(close,1)_d - mean(ret(close,1),10)_d, so a new-high session that printed an above-window-average close return counts more strongly, and a new-high session with below-average momentum counts less. HighSupport10 = sum(where(high == ts_max(high,10), volume*close*w, 0), 10); LowSupport10 = sum(where(low == ts_min(low,10), volume*close*w, 0), 10); Total10 = sum(volume*close, 10). Raw = (HighSupport10 - LowSupport10)/Denom with Denom = where(Total10 > 0, Total10, 1), so the divisor is strictly positive under any evaluation order; the outer where maps degenerate Total10 <= 0 to 0. Ties resolve by the average-rank convention; the expression is fully deterministic. Factor = rank(Raw); uncertainty in sign of w is absorbed into the signed raw statistic and does not affect determinism. Mechanism (hypothesis, untested): dollar volume concentrated on a session that prints a 10-session high, and especially on such a session with an above-mean close return, indicates accumulation that is not completed at the open auction, so the five-day open-to-open return should continue upward; symmetric negative weight applies to new-low sessions with below-mean returns. The control removes both the high/low direction conditioning and the return weighting, leaving the plain 10-session dollar-volume level, so it isolates the timing/return-conditioned direction channel rather than the volume level. No archived metric applies to this primary or control; both are untested and must be freshly measured under frozen descriptive RankIC/net-return gates.

Registered primary:

```text
rank(where(sum(volume*close,10)>0,(sum(where(high==ts_max(high,10),volume*close*(ret(close,1)-mean(ret(close,1),10)),0),10)-sum(where(low==ts_min(low,10),volume*close*(ret(close,1)-mean(ret(close,1),10)),0),10))/where(sum(volume*close,10)>0,sum(volume*close,10),1),0))
```

Registered control:

```text
rank(where(sum(volume*close,10)>0,sum(volume*close,10),0))
```

Direction: -1; source references: alpha055, alpha088; nearest training reference: alpha018.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.004539 | 0.006342 | 0.0436 | 0.0592 | -5.8196% | -0.207 | 8.6786% | 4.9810% | 13/36 (0 ties) | 36.11 |
| validation | 0.010993 | 0.012613 | 0.0777 | 0.0875 | 1.7569% | 0.307 | 2.9984% | 5.3553% | 26/36 (0 ties) | 72.22 |
| historical review | -0.015672 | -0.011975 | -0.1455 | -0.1081 | -3.0802% | -0.565 | 5.1064% | 5.2962% | 0/36 (0 ties) | 0.00 |

Historical-review mark: `not_qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha002, alpha003, alpha006, alpha008, alpha010, alpha012, alpha013, alpha014, alpha016, alpha019, alpha020, alpha022, alpha023, alpha024, alpha035, alpha037, alpha040, alpha044, alpha045, alpha046, alpha049, alpha052, alpha054, alpha055, alpha056, alpha060.
Strictly beaten in test: none.

Control validation RankIC: 0.001360; net return: 0.8010%. A paired descriptive comparison does not establish a causal mechanism.

## b2-c5-r2: Volume–range correlation: participation-backed range expansion predicts short-term continuation, thin-range moves predict reversal.

Over the trailing five trading sessions, the time-series correlation between daily high-low range (high - low) and daily volume measures whether wide-range sessions co-occur with heavy participation. A strong positive correlation indicates that the range expansion is backed by sustained order flow, which is hypothesized to persist into the subsequent five-day open-to-open return (continuation); a near-zero or negative correlation indicates price excursions on thin volume, consistent with transient liquidity shocks liable to reverse. Signing this trailing volume-range correlation by the cumulative close-to-close direction over the same window (sign(sum(ret(close,1),5))) aligns the score with the recent move: volume-backed range expansion in the direction of the recent move predicts continuation of the same sign, while thin-range moves predict reversal. Cross-sectional rank forms the final score. Timing note: the signal uses close-based inputs while the label is five-day open-to-open; this alignment is unverified under the frozen signal-lag policy (signal_lag = 1) and is stated as a limitation, not claimed causality. Falsification: if the direction-signed volume-range correlation group does not exhibit a positive forward open-to-open spread in the benchmark-discovery metrics, or if it performs indistinguishably from the range-lag control, the volume-backing mechanism is rejected.

Registered primary:

```text
rank(sign(sum(ret(close,1),5)) * correlation(high-low, volume, 5))
```

Registered control:

```text
rank(sign(sum(ret(close,1),5)) * correlation(high-low, delay(high-low,1),5))
```

Direction: -1; source references: alpha002, alpha031; nearest training reference: b1-c3-r1.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.003950 | 0.003978 | 0.0499 | 0.0473 | 1.5600% | 0.084 | 2.5797% | 6.8202% | 6/36 (0 ties) | 16.67 |
| validation | 0.011176 | 0.012457 | 0.1059 | 0.1152 | 2.6483% | 0.722 | 1.1430% | 7.1116% | 26/36 (0 ties) | 72.22 |
| historical review | 0.004905 | 0.005591 | 0.0519 | 0.0567 | 0.6759% | 0.171 | 1.5011% | 7.1612% | 13/36 (0 ties) | 36.11 |

Historical-review mark: `not_qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha002, alpha003, alpha006, alpha008, alpha010, alpha012, alpha013, alpha014, alpha016, alpha019, alpha020, alpha022, alpha023, alpha024, alpha035, alpha037, alpha040, alpha044, alpha045, alpha046, alpha049, alpha052, alpha054, alpha055, alpha056, alpha060.
Strictly beaten in test: alpha002, alpha003, alpha006, alpha013, alpha014, alpha016, alpha018, alpha022, alpha040, alpha044, alpha054, alpha055, alpha060.

Control validation RankIC: 0.003487; net return: -2.3993%. A paired descriptive comparison does not establish a causal mechanism.

## b2-c1-r1: volume-weighted close-location accumulation/distribution

For each trading session, compute the close-location ratio (close - low) / (high - low + 1e-9), clipped to the unit interval [0, 1]. This measures where the closing price sits within that session's high-low range. Multiply the ratio by a float-turnover proxy volume * close / market_cap (traded dollar volume normalized by market capitalization, i.e., the fraction of shares outstanding changing hands) and sum over the trailing five sessions. A stock that repeatedly closes high in its daily range on elevated turnover relative to market capitalization concentrates its trading activity at upper-range levels; the forward 5-day open-to-open return is hypothesized to be positive for high cross-sectional ranks of this accumulation proxy. The cross-sectional rank is applied at the end so larger values indicate stronger accumulation. This is an untested directional-accumulation hypothesis; no causal mechanism, informed-demand claim, or significance assertion is made. The market_cap normalization makes the same close-location more informative when turnover represents a larger share of shares outstanding. The close-location ratio is clipped to [0,1] and epsilon-guarded, so no unbounded outliers or cap mass points arise. The 5-day window matches the 5-day open-to-open label horizon and is within the frozen 252-session warmup.

Registered primary:

```text
rank(sum(clip((close - low) / (high - low + 1e-9), 0.0, 1.0) * volume * close / market_cap, 5))
```

Registered control:

```text
rank(mean(clip((close - low) / (high - low + 1e-9), 0.0, 1.0), 5))
```

Direction: -1; source references: alpha035, alpha020; nearest training reference: b1-c2-r1.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.005574 | 0.009707 | 0.0350 | 0.0606 | -1.2014% | -0.015 | 9.0050% | 3.9948% | 28/36 (0 ties) | 77.78 |
| validation | 0.003449 | 0.011646 | 0.0184 | 0.0651 | -1.5599% | -0.188 | 6.5217% | 4.0597% | 22/36 (0 ties) | 61.11 |
| historical review | -0.007257 | 0.001815 | -0.0492 | 0.0124 | -5.7791% | -0.903 | 7.5904% | 4.4621% | 5/36 (0 ties) | 13.89 |

Historical-review mark: `not_qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha002, alpha003, alpha006, alpha008, alpha010, alpha012, alpha013, alpha014, alpha016, alpha020, alpha022, alpha023, alpha037, alpha040, alpha044, alpha045, alpha046, alpha052, alpha054, alpha055, alpha056, alpha060.
Strictly beaten in test: alpha002, alpha006, alpha014, alpha022, alpha060.

Control validation RankIC: 0.010469; net return: -1.0994%. A paired descriptive comparison does not establish a causal mechanism.

## b2-c3-r2: Volume‑weighted close‑location accumulation/distribution: heavy‑volume sessions that close near the top of their range signal persistent institutional buying pressure that continues into the next week.

The signal implements the seed's volume-weighted close-location ratio vwcl = sum(volume*(close-low)/(high-low),5)/sum(volume,5). For each session, (close-low)/(high-low) measures the intraday close location within that day's range; a value near 1 means the session closed near its high. Multiplying by volume makes heavy-volume sessions dominate the 5-session aggregate, and dividing by total 5-session volume normalizes to the fraction of traded volume that closed near session highs. A persistently high vwcl is interpreted as accumulation pressure: the bulk of recent volume executed near session highs is not fully reflected in the closing print and is hypothesized to spill into the next five-day open-to-open return, producing a positive cross-sectional relationship. The per-day guard maximum(high-low, 1e-9) keeps the ratio defined on zero-range days (where close=high=low would otherwise give 0/0, and the guard yields 0/1e-9=0) and is retained as a robustness convention; the +1e-9 volume-sum floor similarly avoids zero-volume degenerate divisions. The mechanism is a research interpretation, not an observed result; the signal is untested and must be measured fresh under the benchmark-discovery protocol. Alpha083 (volume_price family) is formula-level inspiration only: it is excluded (observed_vwap) and carries no archived diagnostics. Alpha020 (price family) shows open/close-location terms can carry cross-sectional information in the training period, but its archived metrics bind only to its exact registered expression and do not transfer here.

Registered primary:

```text
rank(sum(volume * ((close - low) / maximum(high - low, 1e-9)), 5) / (sum(volume, 5) + 1e-9))
```

Registered control:

```text
rank(mean((close - low) / maximum(high - low, 1e-9), 5))
```

Direction: -1; source references: alpha083, alpha020; nearest training reference: b1-c2-r1.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.007987 | 0.008771 | 0.0804 | 0.0824 | 12.7740% | 0.480 | 3.0875% | 6.6874% | 28/36 (0 ties) | 77.78 |
| validation | 0.009707 | 0.009974 | 0.0622 | 0.0611 | -0.6593% | -0.108 | 2.8173% | 7.0772% | 19/36 (0 ties) | 52.78 |
| historical review | 0.002693 | 0.003081 | 0.0224 | 0.0236 | -1.8804% | -0.352 | 2.7360% | 7.1512% | 8/36 (0 ties) | 22.22 |

Historical-review mark: `not_qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha002, alpha003, alpha006, alpha010, alpha012, alpha013, alpha014, alpha016, alpha020, alpha022, alpha023, alpha044, alpha045, alpha046, alpha052, alpha054, alpha055, alpha056, alpha060.
Strictly beaten in test: alpha002, alpha006, alpha013, alpha014, alpha022, alpha040, alpha054, alpha060.

Control validation RankIC: 0.010469; net return: -1.0994%. A paired descriptive comparison does not establish a causal mechanism.

## b2-c4-r3: Overnight-vs-intraday decomposition of weekly price move

Over the trailing five sessions, the five-day open-to-open log change decomposes exactly into the sum of overnight gaps g_t = log(open_t) - log(delay(close_t,1)) plus the sum of intraday moves i_t = log(close_t) - log(open_t). The primary expression computes, per name, the absolute share of the weekly move realized in overnight gaps, |sum(g,5)| / |sum(g,5)+sum(i,5)|, signed by the direction of the cumulative intraday move, sign(sum(i,5)). A where-guard assigns a neutral score of 0 when the total weekly move is exactly zero, because there is no directional move to attribute. The signal is cross-sectionally ranked and lagged one day to match the five-day open-to-open prediction protocol. If a weekly move is predominantly built from opening-auction gaps, information is being priced through overnight jumps rather than absorbed during the day session; this slow diffusion is hypothesized to persist over the next five days. A move dominated by intraday order flow is more likely to reflect short-term overreaction and reverse. The sign-only treatment of the intraday term deliberately discards magnitude so that the signal isolates the overnight-share weighting rather than intraday size. This mechanism is a research interpretation, not established evidence. Only supplied open/close fields and integer windows 5 and 1 are used; no VWAP, industry, adv, or executable Python. Adjusted-price and corporate-action conventions are unverified.

Registered primary:

```text
delay(rank(where(abs(sum(log(open)-log(delay(close,1)),5)+sum(log(close)-log(open),5))>0,sign(sum(log(close)-log(open),5))*abs(sum(log(open)-log(delay(close,1)),5))/abs(sum(log(open)-log(delay(close,1)),5)+sum(log(close)-log(open),5)),0)),1)
```

Registered control:

```text
delay(rank(where(abs(sum(log(open)-log(delay(close,1)),5)+sum(log(close)-log(open),5))>0,sign(sum(log(close)-log(open),5)),0)),1)
```

Direction: -1; source references: alpha005, alpha036; nearest training reference: b1-c2-r1.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| train | 0.002717 | 0.002954 | 0.0387 | 0.0392 | -8.4522% | -0.570 | 9.2252% | 6.7877% | 2/36 (0 ties) | 5.56 |
| validation | 0.008247 | 0.009201 | 0.0775 | 0.0819 | 1.7493% | 0.537 | 1.5384% | 7.1908% | 19/36 (0 ties) | 52.78 |
| historical review | 0.001027 | 0.001630 | 0.0111 | 0.0163 | -0.3986% | -0.100 | 2.8957% | 7.1800% | 5/36 (0 ties) | 13.89 |

Historical-review mark: `not_qualified`. This does not rewrite the development identity.

Strictly beaten in validation: alpha002, alpha003, alpha006, alpha010, alpha012, alpha013, alpha014, alpha016, alpha020, alpha022, alpha023, alpha044, alpha045, alpha046, alpha052, alpha054, alpha055, alpha056, alpha060.
Strictly beaten in test: alpha002, alpha006, alpha014, alpha022, alpha060.

Control validation RankIC: 0.008910; net return: 1.0109%. A paired descriptive comparison does not establish a causal mechanism.

## Proposal outcomes

```json
{
  "metric_rejected": 6,
  "development_candidate": 7,
  "insufficient": 12,
  "technical_failure": 5,
  "redundant": 3
}
```

RankIC and all return metrics remain diagnostics, including losses. Development selection is relative-quality eligibility and does not guarantee profitability.

Machine-readable evidence: `artifacts/discovery/studies/study-20261118-v2-001-retry06/factor-leaderboard.json`. The complete research package contains source hashes, model requests/responses, failed attempts and audit lineage.
