# W18-3i: v1.1 (v1 + ROC threshold filter) — метрики и негативный результат

**TL;DR.** v1.1 с threshold=0.75 (откалиброванным на Claude jury runs) — регрессия по
сравнению с v1. Re-калибровка на собственной GigaChat-data показала, что
self-confidence модели плохо ранжирует TP vs FP: 90% уверенности даёт precision
**ниже** 80% (0.345 vs 0.750). Это — **зафиксированный негативный результат для
главы 4 ВКР**, обоснование что naive ROC-threshold не переносится между моделями.

## Конфигурация прогона

- Run: `runs/agent_v1.1_juror.jsonl` (29 PR, 0 errors).
- Threshold: 0.75, calibration source — `agent_v1/calibration_claude_proxy.json`
  (объективно `f0.5`, swept on `jury_main/claude.jsonl` train_only=True).
- Filter применён ДО reflection wrapper: `dropped=11, no_confidence_kept=0`.
- Reflection после фильтра: `kept=23, downgraded=0, dropped=6`.

## Точечные оценки (line+sim matcher, line_tolerance=3, sim=0.75, collapse_critical)

| Agent | n_comments | TP | FP | FN | Precision | Recall | FPR |
|---|---:|---:|---:|---:|---:|---:|---:|
| juror baseline | 96 | 16 | 80 | 86 | 0.167 | 0.157 | 0.833 |
| full pipeline v6 | 74 | 10 | 64 | 92 | 0.135 | 0.098 | 0.865 |
| **v1** | 36 | 14 | 22 | 88 | **0.389** | **0.137** | 0.611 |
| **v1.1 (threshold=0.75)** | 23 | 7 | 16 | 95 | 0.304 | 0.069 | 0.696 |

## Bootstrap 5000 paired (`reports/bootstrap_ci_v11.md`)

| Сравнение | ΔP (95% CI) | p(ΔP) | ΔR (95% CI) | p(ΔR) |
|---|---|---:|---|---:|
| v1 − juror | +0.209 [+0.001, +0.378] ✅ | 0.025 | -0.024 [-0.153, +0.079] ❌ | 0.395 |
| v1.1 − juror | +0.165 [-0.108, +0.561] ❌ | 0.123 | -0.089 [-0.191, +0.000] ✅ | 0.025 |
| v1.1 − v1 | -0.043 [-0.238, +0.262] ❌ | 0.314 | -0.064 [-0.153, +0.014] ❌ | 0.097 |

**Чтение:** v1.1 теряет precision-significance (CI уходит ниже нуля) и **значимо
теряет recall** против juror (95% CI ≤0). Против v1 разница в 95% CI пересекает
0, но 90% CI на recall ≈ показывает trend к ухудшению (p=0.097).

## Калибровка на собственной GigaChat-data (post-hoc)

Распределение confidence в v1 prod-run (36 финальных findings):

| confidence бакет | TP | FP | precision-в-бакете |
|---|---:|---:|---:|
| 70% | 1 | 2 | 0.333 |
| 80% | 3 | 1 | **0.750** |
| 90% | 10 | 19 | 0.345 |

**Главная находка:** GigaChat-2-Max **уверен сильнее всего там, где ошибается чаще**.
Self-confidence НЕ монотонна — bucket "90%" имеет ту же precision, что "70%", а
"80%" — наибольшая. Вероятно, "уверенно" звучащие findings — это часто шаблонные
комментарии про обработку ошибок и null-checks (high-confidence FP-pattern).

Sweep по threshold:

| threshold | keep TP | keep FP | drop TP | drop FP | P-кепнутых |
|---:|---:|---:|---:|---:|---:|
| ≥70% | 14 | 22 | 0 | 0 | 0.389 |
| ≥75% | 13 | 20 | 1 | 2 | **0.394** |
| ≥85% | 10 | 19 | 4 | 3 | 0.345 |

Лучший threshold (0.75) даёт +0.005 к precision, в пределах статистического шума.

## Решения

1. **W2 deployment:** разворачиваем **v1** (БЕЗ threshold-фильтра). v1.1 не идёт
   в прод — даёт регрессию по recall.
2. **Глава 4 ВКР:** включаем как явный негативный результат:
   - ROC-калиброванный threshold с одной модели (Claude) НЕ переносится на другую (GigaChat)
   - Самонастройка GigaChat плохо коррелирует с фактической корректностью
   - Это аргумент за **внешнее ранжирование** (LLM-judge ensemble, или
     "agreement across models") как направление v2
3. **Не повторять опыт с naive ROC-threshold filter** в текущей форме. Если
   возвращаемся к threshold-фильтрам — нужно собирать разметку TP/FP из реальных
   👍/👎 от ревьюеров, переобучать threshold или классификатор.

## Артефакты

- Run JSONL: `runs/agent_v1.1_juror.jsonl`
- Eval metrics: `reports/agent_v1.1_juror_metrics.json`
- Bootstrap report: `reports/bootstrap_ci_v11.md`
- MLflow runs: `experiment=rewai-thesis-baselines`, run_name=`agent v1.1 (v1 + ROC threshold=0.75)` и `bootstrap CI v1.1 (5000 paired)`
- Калибровочный конфиг: `agent_v1/calibration_claude_proxy.json` (источник проблемы — train на claude.jsonl)
