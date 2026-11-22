# Alpha101 discovery study: execution results (2026-11-18)

The approved three-batch study and its final evaluation are complete. One development candidate was retained; it did not qualify on the frozen final-test gates.

## Scope and accounting

- 3 batches, 15 initial candidates, 42 recorded versions, and 4 measured primary/control pairs.
- HKUST model: `deepseek/deepseek-v4-flash-0731`. C1-C5 used model calls; C6/C7 used deterministic calculations; C8 stored evidence in SQLite and files.
- 208 actual generation attempts: 196 successful structured responses and 12 failed attempts. 309 response replays were not new API requests.
- Conservative budget charges: 2,200,733 tokens; provider-reported observed usage: 1,609,019 tokens. Failed calls can have unknown usage, so budget charges are not an invoice.
- The four execution directories belong to one bounded 15-candidate study. Previously received responses were reused with exact context checks.
- Final version statuses: 33 design/capability insufficiencies, 5 technical failures, 1 similarity rejection, 2 metric rejections, and 1 development candidate. Most versions were not numerically measured.

## Frozen protocol

- Train: 2000-01-01 through 2019-12-01; validation: 2020-01-01 through 2022-12-01.
- Final test: 2023-01-01 through 2026-09-30, the frozen available dataset end.
- Five-day forward open-to-open labels, next-open execution, five-day rebalancing, training-frozen direction.
- Point-in-time universe; top/bottom deciles; each leg 10% NAV, gross exposure 20%; one-way 1 bps actual-notional fee.
- Quality gates: average RankIC >= 0.01, frozen-benchmark percentile >= 60, cumulative net return > 0.
- Maximum training mean daily absolute Spearman similarity < 0.60. The benchmark contains 36 comparable implementations from 101 knowledge cards (39 translations).

## Retained development factor

ID: `b3-c1-r2`. Direction: `1`, calibrated only on training data.

Primary expression:

```text
neutralize(neutralize(rank(mean(where(high - low > 0, clip((open - low)/(high - low), 0, 1), 0.5), 5)), rank(market_cap)), rank(std(ret(close,1),5)))
```

Paired control:

```text
neutralize(neutralize(rank(mean(where(high - low > 0, clip((close - low)/(high - low), 0, 1), 0.5), 5)), rank(market_cap)), rank(std(ret(close,1),5)))
```

Interpretation: five-day mean opening location in the daily range, adjusted sequentially for size and trailing volatility ranks. This is a predictive hypothesis; the paired comparison does not establish a causal mechanism.

| Period | Pearson IC | RankIC | ICIR | RankICIR | Cumulative net return | Sharpe | Maximum drawdown | Mean daily turnover |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Train | 0.006119 | 0.005200 | 0.066436 | 0.050604 | 3.6512% | 0.186144 | 3.3896% | 6.7788% |
| Validation | 0.011668 | 0.013385 | 0.081535 | 0.087215 | 2.0783% | 0.502971 | 1.4962% | 7.0449% |
| Final test | 0.003957 | 0.006538 | 0.034494 | 0.052121 | 0.6431% | 0.143547 | 1.7701% | 7.1107% |

Validation benchmark percentile: **77.78**. Maximum training similarity: **0.497311**, nearest reference `alpha038`.

Final-test percentile: **44.44**. Mark: **`not_qualified`**. RankIC and percentile failed; net return passed. The development identity is preserved. All 36 test baselines were comparable; the candidate had 933 valid daily RankIC observations.

## All measured development versions

| Version | Validation RankIC | Benchmark percentile | Net return | Maximum training similarity | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| b1-c4-r2 | 0.021724 | 100.00 | 0.5563% | 0.668222 | redundant |
| b2-c4-r2 | -0.003831 | 2.78 | -0.0888% | 0.114498 | metric_rejected |
| b3-c1-r2 | 0.013385 | 77.78 | 2.0783% | 0.497311 | development_candidate |
| b3-c4-r2 | -0.016042 | 0.00 | -2.4664% | 0.211490 | metric_rejected |

## Evidence and isolation

- Batch memory snapshots contained 21, 36 and 51 records. No current-batch or final-test record was visible in those snapshots.
- The development factor index contains all 42 versions, expressions, controls, mechanisms, feedback and available development metrics. It excludes final-test metrics.
- Final evaluation preserved the frozen candidate list, direction, implementation and data-prefix fingerprint. Test results were appended as phase=test and do not feed development.
- The initial interruption was an output limit; a later run hit its wall-clock timeout. C5 extra fields caused another interruption, recovered with strict JSON Schema for new C5 calls. Failed calls remained charged.

Files:

- [Development factor index](../artifacts/discovery/studies/study-20261118-004/development-factor-index.json)
- [Final-test report](../artifacts/discovery/studies/study-20261118-004/final-test/report.json)
- [Complete evidence package](../artifacts/discovery/studies/study-20261118-004/research-evidence-complete.zip)
- [Audit summary](../artifacts/discovery/logs/study-20261118-004-audit.json)

## Engineering follow-up

Routing v2 passed 143 relevant regression tests after application to the main workspace; Ruff and the frontend build also passed. Fixes cover same-candidate control repairs, full issue feedback, remaining revision counts, contradictory design rulings, imported failure diagnoses, scoped C5 JSON Schema, and discovery transport/output defaults. The current workspace received these fixes after the executed source and evidence were archived. No additional live model search was started. These changes do not reclassify or retune this study.

The run demonstrates an executed research workflow and a development candidate. It does not demonstrate a final-test-qualified factor or establish that knowledge assistance improves factor quality relative to an unassisted control study.
