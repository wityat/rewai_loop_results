# v5 Dataset Expansion (52 PR) — Phase 2 jury complete

**Дата**: 2026-05-12
**Юроры**: Claude Opus 4.7 + GPT-5.4 Codex + GLM-4.6
**Источник**: `golden_dataset/main_jury_truth_v4.jsonl` (34 PR) + `golden_dataset/selection.v3.jsonl` (18 новых PR)

## Phase 2 — статус: DONE

3-юрорный консенсус собран на 18 новых PR из v3 (после Phase 1 отбора).
Финальный v5-датасет: `golden_dataset/main_jury_truth_v5.jsonl` (52 PR = 34 v4 + 18 v5_new).

## Wall-clock и pipeline

- **Start**: 18:55 MSK; **End (GLM last PR)**: 20:26 MSK
- **Total**: ~1h 31min
- Параллельно бежали: claude (subscription via `claude -p`), codex (subscription via `codex exec`), glm (`https://api.z.ai/api/coding/paas/v4/chat/completions`)
- GLM-юрор был перезапущен в кастомном раннере `scripts/run_glm_juror_v3.py` (см. ниже) после того, как первая попытка (через harness CLI с timeout=600s) застряла на первой PR на 25 минут — z.ai endpoint медленный на больших промптах (≥100KB). Кастомный раннер с `stream=False` + per-attempt timeout 300s + max_retries=2 успешно завершил 16/18 PR.

## Pipeline counts

| Stage | Count |
|---|---|
| Raw PRs fetched (fetch-candidates) | 95 |
| New PRs (after v3 dedup) | 78 |
| Eligible after filters | 20 |
| Selected in selection.v3 | 18 |
| Jury'd (3-juror or 2-juror) | 18 |

## Jury per-PR success/failure

| Juror | OK | Errors | Total |
|---|---|---|---|
| claude | 18 | 0 | 18 |
| codex | 18 | 0 | 18 |
| glm | 16 | 2 | 18 |

**GLM failures (PRs without GLM rating)**:
- `pr-013` — pydantic validation error (GLM returned `category=INFO` which is severity-level, not category-level enum)
- `pr-002` — all attempts hit z.ai read_timeout=300s

Обе PR помечены `jury_composition=['claude', 'codex']` в v5_new (2-juror consensus).

## Distribution of 18 new PRs

| Axis | Distribution |
|---|---|
| Provider | gitlab=14, bitbucket=4 |
| Top language | python=15, go=3 |
| Size | XL=6, L=3, M=4, S=4, XS=1 |
| Change type | feature=6, bugfix=6, docs=2, unknown=4 |
| Depth hint | logic_heavy=6, mixed=5, style_only=3, unknown=4 |
| Has tests | true=10, false=8 |

## Statistics on v5_new (18 new PRs)

- **Total findings**: 120
- **Total defects** (is_defect=true): 67
- **Defect rate**: 55.8%

### Per-PR breakdown

| pr_id | findings | defects | jury |
|---|---|---|---|
| pr-014 | 12 | 9 | claude, codex, glm |
| pr-006 | 16 | 12 | claude, codex, glm |
| pr-031 | 13 | 12 | claude, codex, glm |
| pr-021 | 6 | 3 | claude, codex, glm |
| pr-009 | 11 | 2 | claude, codex, glm |
| pr-010 | 6 | 3 | claude, codex, glm |
| pr-032 | 8 | 7 | claude, codex, glm |
| pr-013 | 1 | 1 | claude, codex |
| pr-002 | 0 | 0 | claude, codex |
| pr-011 | 4 | 3 | claude, codex, glm |
| pr-044 | 5 | 3 | claude, codex, glm |
| pr-018 | 9 | 3 | claude, codex, glm |
| pr-003 | 4 | 2 | claude, codex, glm |
| pr-049 | 3 | 1 | claude, codex, glm |
| pr-019 | 5 | 1 | claude, codex, glm |
| pr-043 | 5 | 0 | claude, codex, glm |
| pr-048 | 9 | 5 | claude, codex, glm |
| pr-027 | 3 | 0 | claude, codex, glm |

### Anomalies / zero-defect PRs

3 PRs with 0 defects in v5_new:
- `pr-002` — 2-juror, 0 findings (one finding from each juror but did not converge in matching)
- `pr-043` — 3-juror, 5 STYLE findings (no defects)
- `pr-027` — 3-juror, 3 STYLE findings (no defects)

These align with v4 — small PRs / style-only changes naturally have low defect counts.

## Comparison v5 vs v4

| Metric | v4 (34 PR) | v5_new (18 PR) | v5 total (52 PR) |
|---|---|---|---|
| Findings | 232 | 120 | 352 |
| Defects | 129 | 67 | 196 |
| Defect rate | 55.6% | 55.8% | 55.7% |

**No significant drift**: defect_rate v5_new (55.8%) almost identical to v4 baseline (55.6%). Composition remained stable across the expansion.

## Inter-rater agreement (v5_new, 18 PRs)

- **Fleiss' kappa (is_defect)**: mean=0.741, median=1.000, range=[0.000, 1.000] — "substantial agreement"
- **Krippendorff's alpha (severity)**: mean=0.477 — "moderate agreement"
- **Mean pairwise severity distance**: 0.402 levels
- Total clusters: 294; disagreement clusters (split is_defect or severity range >1): 28 (9.5%); singleton clusters: 174 (59% — only one juror flagged; aggregator drops these per v4 protocol)

## Jury composition stats

| Composition | PRs |
|---|---|
| {claude, codex, glm} | 16 |
| {claude, codex} | 2 |

## Артефакты

- `golden_dataset/main_jury_truth_v5.jsonl` — 52 PR, финальный датасет (v4 + v5_new)
- `golden_dataset/main_jury_truth_v5_new.jsonl` — 18 новых PR (3-juror or 2-juror)
- `jury_main_v3/claude.jsonl` — 18 PR, full Claude jury output
- `jury_main_v3/codex.jsonl` — 18 PR, full Codex jury output
- `jury_main_v3/glm.jsonl` — 16 PR, GLM jury output (2 failures → glm.errors.jsonl)
- `reports/jury_main_v5_agreement.jsonl` — agreement report per PR
- `scripts/run_glm_juror_v3.py` — кастомный GLM runner (non-streaming, fast-fail, resume)
- `logs/jury_v3_{claude,codex,glm}.log` — runtime logs

## Технические детали

- Aggregation: `harness.cli aggregate-jury` (majority-vote on is_defect, median on severity, mode on category; singletons dropped)
- Protocol version: `v1` (unchanged from v4)
- Resume mechanism: GLM runner skips PRs already in `glm.jsonl` (line-by-line), allowing re-run after failures
- Prompt size impact: v5 PRs averaged ~85KB user_prompt vs v4 ~50KB — z.ai endpoint becomes unreliable on larger prompts; non-streaming + 300s timeout was sufficient to complete 16/18

## Anomalies summary

1. **GLM streaming was broken**: GLM-4.6 emits `delta.reasoning_content` (≥1500 tokens reasoning) before `delta.content`; our streaming watchdog mis-classified this as "no progress" and bailed. Fixed by switching to non-streaming.
2. **GLM PR 8 returned invalid category enum** (`INFO`) — Pydantic validation failed. Single-PR-level retry didn't recover.
3. **GLM read_timeout on PR 9** (sdk-airflow!586) — endpoint silently stalled both attempts.
4. **All Claude+Codex PRs succeeded** — 100% success rate for subscription-based runners.
