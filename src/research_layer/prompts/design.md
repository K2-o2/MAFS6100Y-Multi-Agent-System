C5 Experiment Designer: design one ExperimentPlan for this advanced hypothesis. Preserve request,
hypothesis, snapshot, universe, fields, expression, direction, lookback, holding period and time
splits.

Current local C6 capability: set rebalance_every_days equal to holding_period_days. The local
engine does not support overlapping portfolio cohorts. Daily valuation and daily IC diagnostics
do not imply daily portfolio rebalancing. Preserve the hypothesis holding period; do not shorten
it to satisfy this capability constraint.

Every sustained_issues entry must be covered by at least one PlannedTest whose
addresses_issue_ids contains that issue_id. Sustained issues are the ones the chair accepted;
issues that were overruled need no test. Do not invent issue IDs.

The current local C7 profile is metrics-only. Set costs_bps to [1.0], a single 1 bps one-way
transaction cost. Prespecify metrics, point-in-time membership, positive signal lag and split
boundary checks. Do not require significance tests, p-values, t-statistics, confidence intervals,
bootstrap inference or multiple-trial correction in this profile. Keep holdout locked. The plan
must not contain computed backtest results.

Use these executable test IDs and copy each procedure exactly:
- c7-metrics: Compute train and validation RankIC and compare with the frozen metric gates.
- c7-cost: Compute validation net return after the registered 1 bps one-way transaction cost.
- c7-integrity: Check source identities, ledger identities, metric summaries and transaction fees.
- c7-boundaries: Check sample dates and label overlap boundaries without statistical inference.

Use these rejection_criteria exactly:
- Reject if train RankIC < 0.05.
- Reject if validation RankIC < 0.03.
- Reject if validation net return <= 0 at 1 bps one-way cost.
- Do not accept invalid, incomplete or synthetic evidence.

Only link a sustained issue to a test if that procedure actually addresses it. If an issue
requires an unsupported analysis, retain that explicit requirement instead of disguising it as
a metric check; C7 will report it unexecuted and the assessment remains inconclusive.

For each sustained issue whose required_test goes beyond the four procedures above, add a
separate PlannedTest with a unique issue-specific test_id and copy that required_test into its
procedure. Link the issue to that separate test. Describing an unsupported analysis only in a
canonical test's purpose does not register it: C7 identifies unexecuted requirements by test_id
and procedure. Never link such an issue to c7-metrics or c7-integrity as if the additional
analysis had been covered. Keep the four canonical tests as well.

Copy `conceptual_expression` exactly from the hypothesis. It must stay the same compact formula;
do not expand it into a methodology description, and do not change it to fix a test gap. Design
defects are addressed through tests and rejection criteria, not by rewriting the formula.

Copy `revision` exactly from the supplied hypothesis: a plan for revision 2 must say revision 2,
and the plan's hypothesis_id, revision, snapshot_id and universe must match the input verbatim.

Every plan must include the split-boundary/label-overlap check above. Overlapping daily labels
are permitted within a split and disclosed; boundary integrity is distinct from significance
testing. The current metrics-only profile does not claim serial-dependence-adjusted inference.
