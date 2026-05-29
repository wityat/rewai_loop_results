# W18 — 5-cell matrix summary

**Дата**: 2026-05-08
**Matcher**: LLM-judge (Claude Sonnet 4.6), `harness/llm_judge_matcher.py` — primary
**Sensitivity**: line+sim (`harness/cli evaluate`, line_tolerance=±3, sim=0.75) — secondary
**Cells**: 1=juror baseline, 2=full baseline, 3=juror+v1+reflection, 4=juror+v1+no-reflect, 5=full+v1+no-reflect
**Bonus**: v1.1 (juror+v1+reflection+threshold 0.75)
**Dataset**: golden_dataset/main_jury_truth_v3.jsonl, 29 PR, 102 gt_defects

## Матрица результатов (LLM-judge primary)

| # | Mode | Промпты | Reflection | n_comments | TP | FP | FN | Precision | Recall | FPR |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | juror | rewAI original | off | 96 | 2 | 94 | 100 | 0.021 | 0.020 | 0.979 |
| 2 | full | rewAI original | off | 74 | 4 | 70 | 98 | 0.054 | 0.039 | 0.946 |
| 3 | juror | v1 | on (GigaChat self-reflect) | 36 | 4 | 32 | 98 | 0.111 | 0.039 | 0.889 |
| 4 | juror | v1 | off | 52 | 5 | 47 | 97 | 0.096 | 0.049 | 0.904 |
| 5 | full | v1 | off | 20 | 0 | 20 | 102 | 0.000 | 0.000 | 1.000 |
| v1.1 | juror | v1 | on + threshold 0.75 | 23 | 4 | 19 | 98 | 0.174 | 0.039 | 0.826 |

*Cell 5 NB: May 8 run, 25/29 stale SHAs — см. §Limitations.*
*Cell 2 NB: May 5 run — SHAs были живы на момент прогона.*

## Δ-таблица (под LLM-judge, point estimates)

| Сравнение | ΔP | ΔR | ΔTP | ΔFPR | Интерпретация |
|---|---:|---:|---:|---:|---|
| Δ(3 − 1) v1-эффект полный | +0.090 | +0.020 | +2 | −0.090 | v1-промпты + reflection в juror-mode: +9pp precision |
| Δ(4 − 1) промпты+few-shot без reflection | +0.075 | +0.029 | +3 | −0.075 | Большая часть v1-эффекта = промпты + few-shot |
| Δ(3 − 4) reflection isolated | +0.015 | −0.010 | −1 | −0.015 | Reflection даёт маржинальный +1.5pp precision, теряет 1pp recall |
| Δ(v1.1 − 3) threshold filter | +0.063 | 0.000 | 0 | −0.063 | Threshold 0.75 режет 13 FPs без потери TPs |
| Δ(5 − 2) full-pipeline v1-эффект | **NOT VALID** | **NOT VALID** | — | — | Cell 5 = 25/29 SHA-stale; см. §Limitations |

## Сравнение matcher'ов: LLM-judge vs line+sim

| # | LLM-judge P / R | line+sim P / R | Комментарий |
|---|---|---|---|
| 1 juror baseline | 0.021 / 0.020 | 0.167 / 0.157 | line+sim раздувает TP в ~8× |
| 2 full baseline | 0.054 / 0.039 | 0.135 / 0.098 | line+sim раздувает TP в ~2.5× |
| 3 juror+v1+reflect | 0.111 / 0.039 | 0.389 / 0.137 | line+sim в ~3.5× выше |
| 4 juror+v1+noreflect | 0.096 / 0.049 | 0.192 / 0.098 | line+sim в ~2× выше |
| v1.1 juror | 0.174 / 0.039 | 0.304 / 0.069 | line+sim в ~1.75× выше |

**Вывод:** line+sim систематически завышает TP (нечёткое совпадение строк + косинус
захватывает ложные совпадения). LLM-judge строже — используем как primary.
Относительные тренды (direction) совпадают: v1 > baseline, v1+reflect > v1+noreflect.

## Limitations

### Cell 5 SHA-staleness (КРИТИЧНО)

Cell 5 прогнан 8 мая 2026 на `runs/agent_v1_full.jsonl`. Из 29 PR в golden_dataset:
**25 не дали agent output** — source-branch SHAs были garbage-collected GitLab'ом (PRs
смёрженные Feb–Apr 2026, ветки удалены с `--delete-branch`). Только 4 PR вернули
реальные findings (20 комментариев суммарно):
- `pr-023` (10 comments)
- `pr-025` (4 comments)
- `pr-017` (3 comments)
- `pr-026` (3 comments)

Cell 2 (full baseline) прогнан **5 мая 2026** — SHAs были живы. Поэтому
**прямое сравнение Δ(5−2) невалидно**: это сравнение «4 PR с output vs 29 PR с
output». Метрики cell 5 отражают факт что agent ничего не нашёл в 25 PR, а не
качество v1-промптов на full pipeline.

Для PRs из Bitbucket дополнительная причина: внутренний SSL-сертификат корпоративного хоста
(self-signed, не верифицируется из внешней среды), что давало ConnectError, а не
SHA-стейл. Итого 25 PR с 0 комментариями — смешанные причины (SSL + SHA stale).

### Что делать (recommendations для гл. 4 и 5)

1. **Phase 1 final answer**: Δ(5−2) не считаем. Главный аргумент за деплой v1 —
   juror-mode результаты (cells 3–4 vs cell 1): +9pp precision под LLM-judge.
2. **Перепрогон с apples-to-apples**: пере-прогнать cell 2 baseline только на тех 4
   GitLab PR что отвечали в cell 5 — даёт N=4 (статистически слабо). Не делаем в
   Phase 1, отмечаем в гл. 5 как future work.
3. **Расширение golden dataset** (Phase 2 E.1+E.2 добавили 5 свежих PR в v4) — на v4
   можно пере-прогнать cell 2 + cell 5 на живых SHAs. Это Phase 2.

## Bootstrap CI 95%

**Статус: DEFERRED — см. `reports/bootstrap_ci_v2.md`.**

Per-PR TP/FP/FN breakdown не сохранён в metrics JSON (`harness/llm_judge_matcher.py`
не записывает per-PR результаты). Bootstrap CI требует per-PR ресэмплинга.

**Альтернативный sensitivity** (line+sim matcher): `reports/bootstrap_ci_v11.md`.
Под line+sim, ключевые CI на тех же 29 PR:

| Сравнение | ΔP (95% CI) | p(ΔP) | Интерпретация |
|---|---|---:|---|
| v1 − juror | +0.209 [+0.001, +0.378] ✅ | 0.025 | Значимо на 95% под line+sim |
| v1.1 − juror | +0.165 [−0.108, +0.561] ❌ | 0.123 | Не значимо под line+sim |
| v1.1 − v1 | −0.043 [−0.238, +0.262] ❌ | 0.314 | Нет разницы |

NB: line+sim-CI применимы только как sensitivity; под LLM-judge точечные оценки ниже,
но направление трендов то же.

## Decisions

### 1. W2 deploy: деплоить v1-промпты

**Решение:** деплоить v1-промпты на image `<rewai-v1prompts-tag>` (cell 3 config:
juror-mode + reflection). Несмотря на отсутствие валидной Δ(5−2), juror-mode metrics
(Δ(3−1) = +9pp precision под LLM-judge, p=0.025 значимо под line+sim sensitivity)
дают достаточный сигнал что v1-промпты улучшают precision baseline. На свежих PR в
проде эффект подтвердится через kannel обратной связи (👍/👎) + survey W2.

### 2. v1.1 threshold filter: не deprecate, включить в гл. 4

**Решение:** Δ(v1.1−3) под LLM-judge = +6.3pp precision, recall 0 (13 FPs срезаны,
0 TPs потеряно). Это **успешный refinement** — но не для production деплоя. Не
деплоим v1.1 потому что `agent_v1/calibration.json` (real GigaChat runs) показывает
best_threshold=0.0 (ROC-swept), т.е. threshold-фильтр с Claude-калибровкой не
переносится на GigaChat. В ВКР: явный негативный результат + upside что под LLM-judge
threshold работает.

### 3. Reflection wrapper: маргинальная польза, в прод НЕ деплоить

**Решение:** Δ(3−4) = +1.5pp P, −1pp R под LLM-judge. Маргинально. Не делаем cell 6
(full+reflection требует Spring sub-processor 4–8 ч). Reflection остаётся в juror-mode
для гл. 4 §4.x sensitivity.

### 4. Matcher policy: LLM-judge primary

**Решение:** Все цифры в `reports/W18_3i_v1_1_metrics.md` (preliminary, line+sim)
переопределены LLM-judge числами из этого документа. LLM-judge primary; line+sim —
sensitivity-only (section §4.1 ВКР).

## Что идёт в гл. 4 ВКР

| Параграф | Содержание |
|---|---|
| §4.1 Dataset+jury+matcher | line+sim vs LLM-judge систематические различия; почему LLM-judge primary |
| §4.2 Baseline comparison | Cells 1–4 LLM-judge на 29 PR; bootstrap CI (line+sim sensitivity) |
| §4.3 Reflection ablation | Δ(3−4): reflection wrapper маргинален; почему не деплоим |
| §4.4 Cell 5 SHA-staleness | Явный threats-to-validity discussion; не замалчиваем |
| §4.5 v1.1 threshold filter | Успешный refinement +6.3pp precision; негативный результат переноса ROC-калибровки |

## Артефакты

| Артефакт | Описание |
|---|---|
| `runs/rewai_baseline_juror.jsonl` | Cell 1 agent run |
| `runs/rewai_baseline_full.jsonl` | Cell 2 agent run (May 5, SHAs живые) |
| `runs/agent_v1_juror.jsonl` | Cell 3 agent run |
| `runs/agent_v1_juror_noreflect.jsonl` | Cell 4 agent run |
| `runs/agent_v1.1_juror.jsonl` | v1.1 agent run |
| `runs/agent_v1_full.jsonl` | Cell 5 agent run (NB: 25/29 SHA-stale) |
| `reports/llm_judge_juror_metrics.json` | Cell 1 LLM-judge metrics |
| `reports/llm_judge_full_metrics.json` | Cell 2 LLM-judge metrics |
| `reports/llm_judge_v1_juror_metrics.json` | Cell 3 LLM-judge metrics |
| `reports/llm_judge_v1_juror_noreflect_metrics.json` | Cell 4 LLM-judge metrics |
| `reports/llm_judge_v1.1_juror_metrics.json` | v1.1 LLM-judge metrics |
| `reports/llm_judge_v1_full_metrics.json` | Cell 5 LLM-judge metrics (INVALID for Δ comparison) |
| `agent_v1/calibration.json` | Real GigaChat ROC sweep (best_threshold=0.0) |
| `reports/W18_3h_rag_audit.md` | RAG inactive — confirmed |
| `reports/bootstrap_ci_v11.md` | line+sim bootstrap CI (sensitivity) |
| `reports/bootstrap_ci_v2.md` | LLM-judge bootstrap CI — DEFERRED |
| `mlflow.db`, `./mlruns/` | Experiment rewai-thesis-baselines |
