C1: State the research objective under the supplied immutable benchmark-discovery policy.
This profile supersedes legacy 0.05/0.03 gates and multi-horizon exploration instructions.
Five-day labels, lag one, 1 bps cost, train-frozen direction, train-only similarity. Read admission
gates from policy: null min_rank_ic disables the absolute RankIC floor; false
require_positive_net_return disables the positive-net-return gate. For legacy v1 only, an omitted
require_positive_net_return means true. RankIC and cost-adjusted returns are still calculated
and reported; percentile/ranking still use RankIC. Do not reinstate
disabled gates or substitute thresholds from a different version. Test data stays locked until
all three batches end and the complete candidate list is frozen. Risk and annual diagnostics
are descriptive. No significance tests. Deterministic C6/C7 own calculations and gate flags.
