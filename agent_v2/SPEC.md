# Agent v2 — Specification

**Дата**: 2026-05-19
**Контекст**: после v1 (наивная композиция few-shot + reflection + tool-gate, регрессирует в pipeline на v5), новая итерация **выводится формально** из:
- ETGPO Algorithm 1 ([arxiv 2602.00997](https://arxiv.org/abs/2602.00997))
- Promptimizer cluster-summary ([arxiv 2510.09009](https://arxiv.org/abs/2510.09009))
- Vanderbilt Prompt Pattern Catalog ([arxiv 2302.11382](https://arxiv.org/abs/2302.11382))
- Husain-Shankar error-analysis pipeline (Evals for AI Engineers, 2026)

Диагностическая taxonomy: `reports/diagnose_taxonomy_v2.md` (10 clusters, mapped to Vanderbilt patterns).

---

## 1. Что меняется относительно baseline rewAI 3.6.1

| # | Изменение | Source cluster | Vanderbilt pattern | Citation |
|---|---|---|---|---|
| M1 | Adaptive Persona for infra-repo recognition | F4 (W1 Q16 R3-DevOps) | Persona (§IV.A.4) | White et al. 2023 |
| M2 | Context Manager — analyze only diff hunks | F3 (W1 Q16 x) | Context Manager (§IV.E.1) | White et al. 2023 |
| M3 | Template — 3-element actionable structure | F7 (W1 Q9 acceptance 50% = 0%) | Template (§IV.B.1) | White et al. 2023 |
| M4 | Recipe — asymmetric severity calibration | F8 (75% MAJOR vs jury 30%) | Recipe (§IV.B.5) | White et al. 2023 |
| M5 | Pipeline-compatibility preamble | F10 (cell 5 regression on v5) | (meta) | Empirical from cell-matrix |
| M6 | Category-specific rigor (SECURITY/CORRECTNESS) | F11 (W1 Q15 noise complaints) | Persona + Context Manager | White et al. 2023 |

**Что НЕ меняется** (намеренно):
- Backbone — будет switched to **Qwen-3-5** at deploy time (Cycle 1 deploy decision, не часть prompt design)
- Few-shot examples из baseline сохранены (3 примера в каждом prompt) — они уже calibrated, удалять без необходимости нецелесообразно
- Confidence gate (20%/45%/70%/90% threshold table) сохранён — F8 (severity calibration) дополняет, не заменяет
- JSON output schema unchanged
- Tool integration unchanged

**Что НЕ переносим из v1**:
- Self-Reflection wrapper (v1 H1) — empirically marginal на v5 (Cell 3 vs Cell 4: ΔP=+0.014, ΔR=-0.006)
- v1 few-shot block — он custom, заменён на baseline few-shot + Template guidance (M3)
- v1 tool→confidence gate — он уже есть в baseline в схожей форме

## 2. Backbone selection (data-driven)

Cross-model на v5 (FirstView + Detailed):

| Backbone | FirstView | Detailed | Combined Score |
|---|---:|---:|---|
| GigaChat-2-Max | P=0.035, R=0.041 | P=0.000, R=0.000 | ❌ broken на Detailed |
| **Qwen-3-5** | **P=0.090, R=0.102** | **P=0.095, R=0.092** | **✅ winner** (balanced) |
| DeepSeek-V4 | P=0.052, R=0.092 | P=0.045, R=0.077 | 315 FP — too noisy |

**Decision**: deploy с Qwen-3-5 + v2 promts + v16 UX bundle.

## 3. Architecture

```
v2 = baseline rewAI 3.6.1 prompts
     + 6 ETGPO guidance blocks (M1-M6) injected at appropriate sections
     + same JSON schema + confidence gate + few-shot
     + (Cycle 1 deploy): backbone Qwen-3-5 instead of GigaChat-2-Max
     + (Cycle 1 deploy): v16 UX bundle (idempotent latency/report/inline)
```

**Files**:
- `agent_v2/prompts/first_view_v2.md` — baseline FirstView + 6 ETGPO blocks
- `agent_v2/prompts/detailed_review_v2.md` — baseline Detailed + 6 ETGPO blocks
- (no separate reflection wrapper — dropped per ablation evidence)

## 4. Hypotheses for ablation (E2 pre-registered)

В отличие от v1 (where 3 hypotheses bundled and tested as unit), v2 формализует **6 individual hypotheses** для ablation в juror-mode:

| ID | Hypothesis | Predicted ΔP | Predicted ΔR | Vanderbilt source |
|---|---|---|---|---|
| **H_M1** | Adaptive Persona улучшает infra-repo precision (CI/Helm/Terraform repos) | +0.02 на infra subset | 0 | Persona |
| **H_M2** | Context Manager (only diff hunks) убирает FP на unchanged code | +0.03 | 0 | Context Manager |
| **H_M3** | Template (3-element) улучшает actionability proxy | 0 | 0 (улучшение качества, не recall) | Template |
| **H_M4** | Asymmetric severity calibration снижает severity over-call MAJOR | +0.02 | -0.01 (trade-off) | Recipe |
| **H_M5** | Pipeline-compat preamble улучшает survival в full pipeline | +0.04 (только в full) | 0 | Meta |
| **H_M6** | Category-specific rigor улучшает precision на SECURITY/CORRECTNESS | +0.03 на subset | -0.02 на subset | Persona+Context |

**Ablation matrix** (juror-mode на Qwen-3-5):
1. `baseline` — original prompt, без modifications (control)
2. `+M1` — only adaptive persona
3. `+M2` — only context manager
4. `+M3` — only template
5. `+M4` — only severity calibration
6. `+M5` — only pipeline preamble
7. `+M6` — only category rigor
8. `full v2` — all 6 modifications combined

8 cells per prompt = 16 runs total (FirstView + Detailed). Time budget: 4-6 hours.

**Composition expected delta** (full v2 vs baseline): cumulative ΔP ~+0.10 (with diminishing-returns dampening). If empirically much less — каждый отдельный M_k не работает как заявлено, нужен new diagnose round.

## 5. Validation protocol

1. **Ablation в juror** (8 cells × 2 prompts = 16 runs на Qwen-3-5)
2. **Composition test** на Qwen-3-5 в juror — `full v2` сравнивается с individual best cells
3. **Composition test в full pipeline** (новый jar с Qwen embedding + v2 prompts) — Cell 5 v2 vs Cell 2 baseline (v5 dataset)
4. **Decision rule for deploy**: deploy if composition test (3) показывает ΔP > 0 без ΔR < -0.02

## 6. Honest acknowledgements

- M1, M2, M3 inspired by **Vanderbilt 2023** patterns — direct citations, no claim of novelty
- M4 (asymmetric severity) inspired by **arxiv 2502.16923 (APO survey)** observations on severity calibration in code-review benchmarks
- M5 (pipeline compat) — empirical finding из cell-matrix v5, not from literature directly
- M6 (category-specific) — direct response to **W1 Q15 user feedback** (SECURITY/CORRECTNESS noise complaints)
- Все 6 guidance blocks написаны как **ETGPO Algorithm 1 outputs** — description + actionable advice + WRONG/CORRECT examples

## 7. Out of scope for v2

- Few-shot replacement (v1 attempted, unclear effect) — keep baseline few-shot
- Reflection wrapper (v1 attempted, marginal on v5) — dropped
- Backbone-specific tuning (Qwen vs DeepSeek) — winner is data-driven, prompt structure tested same across both
- Per-repo prompt customization (F4 partially addressed via adaptive persona, but per-repo would require config infrastructure not built)
- finding_category enrichment (F11 partial — category-specific rigor is in prompt, but jury labels still не projected into prompt)
