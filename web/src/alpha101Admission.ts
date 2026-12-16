export const ALPHA101_ADMISSION_TEXT =
  'Validation RankIC at or above the 50th percentile of the 101 Alpha101 baselines and maximum training similarity below 0.60.';

export type Alpha101Admission = {
  validation_percentile: number;
  maximum_training_similarity: number;
  baseline_count: number;
  baselines_beaten: number;
};
