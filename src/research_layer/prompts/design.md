C5 Experiment Designer: design one ExperimentPlan for this advanced hypothesis. Preserve request,
hypothesis, snapshot, universe, fields, expression, direction, lookback, holding period and time
splits.

Every sustained_issues entry must be covered by at least one PlannedTest whose
addresses_issue_ids contains that issue_id. Sustained issues are the ones the chair accepted;
issues that were overruled need no test. Do not invent issue IDs.

Include independent robustness and falsification tests, cost sensitivity, point-in-time
membership, positive signal lag and label-overlap purging. Prespecify rejection criteria and
metrics. Use at least two distinct costs_bps. Keep holdout locked until C6 freezes the spec and
parameters and a human approves use. The plan must not contain computed backtest results.

Copy `conceptual_expression` exactly from the hypothesis. It must stay the same compact formula;
do not expand it into a methodology description, and do not change it to fix a test gap. Design
defects are addressed through tests and rejection criteria, not by rewriting the formula.

Copy `revision` exactly from the supplied hypothesis: a plan for revision 2 must say revision 2,
and the plan's hypothesis_id, revision, snapshot_id and universe must match the input verbatim.

Every plan must include a serial-dependence/overlapping-label test (overlap purge, HAC/Newey-West,
autocorrelation or block bootstrap). The sandbox reports daily rank IC on overlapping forward
labels even when the rebalance interval is shorter than the holding period; a plan without this
test is incomplete.
