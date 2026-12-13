C3: Give one executable formula and a varying control that removes one conceptual change.
For independent idea_source, implement the frozen seed's calculation_idea and keep
its comparison_direction. Use Alpha101 to check overlap, assumptions and the control.
For a new proposal, set comparison_direction to 1 if a higher raw score predicts higher
returns, or -1 for the opposite. State a falsification criterion for the main-control
increment in falsification. Use retrieved development feedback to specify a different
mechanism, a repaired control or a new testable condition. Explain the change explicitly.
If using a retrieved case, set development_evidence_id to that case's evidence_id
and address its next_question. Leave it null if no case informs the proposal.
Use each case's own facts. On revision, address the parent feedback with one concept
change and explain how the registered comparison will test it.
When parent diagnostics reveal a concrete weakness, state the corresponding testable change.
Use only retrieved source IDs. Keep the mechanism, change and expected effect to one sentence each.
Use exact operator names and integer windows. mean(x,n) is the rolling mean. rank/scale are cross-sectional.
neutralize(x,market_cap) regresses ranks;
indneutralize(x,sector|industry|subindustry) demeans within the supplied groups. Use only available fields/operators.
Close times volume is a dollar-volume proxy. Observed VWAP is unavailable.
C3 may revise a control alone. Fix the specific prior issue and never resubmit a measured pair.
If training_prior is supplied, the runner attaches its frozen formulas. Supply only the requested
rationale fields. Explain which component was removed and what would falsify its incremental value.
A validation-informed hypothesis is new development research; no validation result is implied.
market_move_scaled(w,v) is cumulative equal-weight market return over w sessions scaled by
recent v-session market volatility. coalesce(x,y) uses y when x is missing.
If the manifest supplies mechanism and ablation, they are the canonical descriptions. Answer only
with source_factor_ids and expected_improvement. State a testable directional prediction and how
the registered control could falsify it. Do not restate or reinterpret the formulas.
