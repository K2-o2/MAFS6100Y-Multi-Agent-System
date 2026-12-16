export type RunSummary = {
  id: string;
  research_id: string;
  question: string;
  universe: string;
  as_of: string | null;
  status: string;
  stop_reason: string | null;
  plans: number;
  calls: number;
  tokens: number;
  model: string | null;
  created: string;
  error: string | null;
};

export type Issue = {
  issue_id: string;
  category: string;
  severity: 'blocking' | 'test_required' | 'advisory';
  concern: string;
  required_test: string;
  evidence_ids?: string[];
  blocker_kind?: string;
};

export type Hypothesis = {
  hypothesis_id: string;
  title: string;
  revision: number;
  conceptual_expression: string;
  direction: string;
  lookback_days: number;
  horizon_tier?: string | null;
  holding_period_days: number;
  mechanism: string;
  prediction: string;
  assumptions: string[];
  falsification: string;
};

export type Entry = {
  call_id: number;
  role: string;
  operation: string;
  kind: string;
  round: number;
  hypothesis_id?: string | null;
  hypotheses?: string[];
  model?: string | null;
  tokens?: number | null;
  seconds?: number | null;
  error?: string | null;
  summary: Record<string, any>;
};

export type MatrixBlock = {
  hypothesis_id: string;
  rounds: number[];
  issues: {
    issue_id: string;
    concern: string;
    category: string;
    severity: string;
    blocker_kind?: string;
    status: string;
    first_round: number;
    repeats: number;
    cells: string[];
  }[];
};

export type Cost = {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_usd: number;
  by_model: { model: string; input_tokens: number; output_tokens: number }[];
};

export type RunDetail = {
  summary: RunSummary;
  request: Record<string, any>;
  result: Record<string, any> | null;
  failure: Record<string, any> | null;
  plans: Record<string, any>[];
  executions: Record<string, Record<string, any>>;
  sandbox: Record<string, Record<string, any>>;
  transcript: Entry[];
  matrix: MatrixBlock[];
  cost: Cost;
  limits: Record<string, any> | null;
};

export type BenchmarkRow = {
  seed_id: string;
  label: string;
  expected_categories: string[];
  expected_keywords: string[];
  expect_blocking: boolean;
  elapsed_seconds: number;
  input_tokens: number;
  output_tokens: number;
  error: string | null;
  attempts: number;
  score: {
    pass: boolean;
    blocking?: boolean;
    categories?: string[];
    category_hit?: boolean;
    keyword_hit?: boolean;
  };
  report?: {
    verdict: string;
    issues: Issue[];
    alternative_explanation?: string;
  } | null;
};

export type BenchmarkRun = {
  id: string;
  provider: string;
  seeds: number;
  passed: number;
  hit_rate: number;
  estimated_usd: number;
  created: string;
  rows: BenchmarkRow[];
};

export type FactorMetrics = {
  rank_ic: number | null;
  ic_ir: number | null;
  quantile_spread: number | null;
  net_quantile_spread: number | null;
  monotonicity: number | null;
  coverage: number | null;
  signal_dates: number | null;
  net_return?: number | null;
  sharpe?: number | null;
  max_drawdown?: number | null;
  turnover?: number | null;
};

export type FactorEntry = {
  factor_id: string;
  name: string;
  expression: string;
  direction: string;
  horizon_days: number;
  horizon_tier?: string | null;
  lookback_days: number | null;
  universe: string;
  research_id: string;
  run_id: string;
  plan_id: string;
  snapshot_id: string;
  status: 'promising' | 'candidate' | 'archived';
  notes: string;
  created: string;
  validation: string | null;
  metrics: FactorMetrics;
  quantiles?: number;
  quantile_mean_returns: number[] | null;
  quantile_mean_excess?: (number | null)[] | null;
  quantile_mean_return_percentile?: (number | null)[] | null;
  quantile_median_return_percentile?: (number | null)[] | null;
  yearly_rank_ic: Record<string, number> | null;
  yearly_history?: { year: number; ic: number | null; window: string }[];
  diagnostics?: {
    daily_ic: { date: string; rank_ic: number; n_pairs: number; n_universe: number; n_factor?: number }[];
    monthly_ic: { month: string; rank_ic: number; n_days: number; positive_ratio: number }[];
    monthly_stability: { month: string; monotonicity: number | null; n_days: number }[];
    quantile_summary: {
      quantile: number;
      n: number;
      dates: number;
      mean_forward_return: number;
      mean_excess_return: number | null;
      mean_return_percentile: number | null;
      median_return_percentile: number | null;
    }[];
    acf: { lag: number; correlation: number; ci: number }[];
    phases: { phase: number; mean: number; n_days: number }[];
    hac: { lag: number; se: number | null; t: number | null; ci_low: number | null; ci_high: number | null }[];
    coverage_series: { date: string; n_universe: number; n_factor?: number; n_pairs: number }[];
    positive_ratio: number | null;
  };
  windows?: Record<string, { rank_ic: number | null; ic_ir: number | null; net_quantile_spread: number | null; net_return?: number | null; signal_dates: number | null; window: { start: string; end: string } }>;
  provenance: Record<string, any> & { alpha101_admission?: import('./alpha101Admission').Alpha101Admission };
};
