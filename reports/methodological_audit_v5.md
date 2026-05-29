# Methodological audit of Cycle 2 runs (13 мая 2026)

Запущено через `.venv/bin/python -m harness.audit_runs`. Использовано для §4.2.7 thesis verification.

```
cell                                lines  uniq   wF  sumF  brErr      P      R  trust  issues
----------------------------------------------------------------------------------------------------------------------------------
cell_1_juror_baseline                  51    51   31   159    n/a  0.031  0.026  HIGH   PARTIAL_COVERAGE (51/52)
cell_3_juror_v1_reflect                52    52    9    50    n/a  0.080  0.020  HIGH   clean
cell_4_juror_v1_noreflect              52    52    9    76    n/a  0.066  0.026  HIGH   clean
cell_v11_juror_v1_threshold            52    52    8    47    n/a  0.085  0.020  HIGH   clean
cell_2_full_baseline_run1              52    52   34   137      4  0.066  0.046  MEDIUM BRANCH_ERR_CAVEAT (4/52)
cell_2_full_baseline_run2              52    52   15    63     52  0.079  0.026  LOW    HIGH_BRANCH_ERR (52/52)
cell_5_full_v1_optimized               52    52   24   130     12  0.023  0.015  MEDIUM BRANCH_ERR_CAVEAT (12/52)
```

## Trust levels

- **HIGH**: 52/52 coverage, no branch errors, no duplicates
- **MEDIUM**: cluster cell with <50% branch-error rate (driver-side caveats acceptable)
- **LOW**: cluster cell with >50% branch-error rate (data not reflecting intended cell behavior)

## Action items

1. Cell 2 Run 2 (LOW trust) — exclude from test-retest analysis; flag in §4.2.6 as deferred
2. Cell 5 v5 (MEDIUM trust) — proceed with point estimates, 12/52 BB SSL caveat documented in §4.2.5b
3. Juror cells (HIGH trust) — use for primary §4.2.3 bootstrap CI claims
