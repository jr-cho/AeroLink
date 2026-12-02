/**
 * Accuracy numbers quoted in the AI sheet. They are the rounded values of `eta_overall_sim_held_out` in
 * `backend/eval-results/aerolink-gbm.json` (`gbm_mean_error_s` 62.4, `cv_mean_error_s` 119.8); a test reads that file and
 * fails when these drift from it.
 */
export const AI_ERROR_S = 62;
export const BASELINE_ERROR_S = 120;
