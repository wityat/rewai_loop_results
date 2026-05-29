# W17-2: Baseline отчёт rewAI на golden dataset

**Статус:** в работе. Юрор-режим завершён, full-rewAI прогон в кластере (см. `runs/rewai_baseline_full.log`).

**Dataset:** `golden_dataset/main_jury_truth_v3.jsonl` — 29 PR, 198 findings (102 реальных дефекта is_defect=True).
**Сплит:** `train.jsonl` 21 PR (для итераций v1/v2/v3), `test.jsonl` 8 PR (заморожен до защиты).

## Сводная таблица

| Режим | TP | FP | FN | Precision | Recall | FPR | SevAcc | SevMAE |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **rewai-juror** | 16 | 80 | 86 | 0.17 | 0.16 | 0.83 | 0.38 | 0.75 |
| **rewai-full-dryrun** | 10 | 64 | 92 | 0.14 | 0.10 | 0.86 | 0.30 | 0.80 |
| **Δ (full vs juror)** | -6 | -16 | +6 | -0.03 | -0.06 | +0.03 | -0.08 | +0.05 |

> Δ показывает вклад инструментов rewAI (JGit tool calls, RAG, sub-processors, ProblemDeduplicator) сверх голого промпта. Это ключевая Threats-to-validity заметка для итераций v1+.

## Конфигурация эксперимента

### Юрор-режим (`rewai-baseline-juror`)
- Скрипт: `harness/run_rewai_juror.py`
- Промпт: rewAI's `ReviewFirstViewPrompt.md` (`harness/rewai_prompts/`)
- Модель: GigaChat-2-Max через CORP scope, temperature=0.0, max_tokens=16000
- Что НЕ участвует: tool calls в репо (getFileContent / grepInFileSystem / getFileTree / findFilesByPattern / getFileLines), RAG (pgvector), sub-processors (Detailed/Context/Validation/Similarity), ProblemDeduplicator
- Output: `runs/rewai_baseline_juror.jsonl` (29 строк)

### Full-dry-run режим (`rewai-baseline-full`)
- Деплоймент: `rewai-dryrun` в ns `rewai`, image `:<rewai-dryrun-tag>` (internal), изолированный topic `webhook-payload-dryrun`
- Env: `REWAI_DRY_RUN=true` → `DryRunRecorder` перехватывает все VCS write'ы
- Driver: `harness/run_rewai_full_dryrun.py` шлёт synthetic GitLab/Bitbucket webhook'и через port-forward, дёргает GitLab API за `diff_refs.{head_sha,base_sha}` и передаёт SHA в payload
- Патчи rewAI (ветка `feature/dry-run`): `GitCloneService`/`GitBranchService` (поддержка SHA как branch + reachable-SHA fetch), `GitUpdateService` (skip rebase/merge под dry-run), `DryRunRecorder` + 3 VcsClient
- Output: `runs/rewai_baseline_full.jsonl` (формат: `{pr_id, comments[], raw_records}`)

## Метрики `rewai-juror` подробно

См. `reports/baseline_juror_analysis.md` — рекалл по категориям, паттерны FP, гипотезы для v1.

Ключевое:
- **Слепые зоны:** ARCHITECTURE / PERFORMANCE / SECURITY recall = 0.00 (16 + 7 + 3 = 26 GT-дефектов пропущены)
- **Шум:** 80 FP, из них 38 помечены ARCHITECTURE по эмодзи и все попали мимо реальных GT-дефектов
- **Severity не дискриминирует:** recall плоский (MAJOR=0.13, MINOR=0.15, INFO=0.21)
- **13/29 PR с TP=0** — на половине датасета юрор не нашёл ни одного из реальных дефектов

## Метрики `rewai-full-dryrun` подробно

_Заполнить после завершения прогона._

## Сравнительный анализ juror vs full

_Заполнить._ Цель — атрибутировать улучшение/деградацию между промпт-only и полным pipeline'ом к конкретным компонентам:
- Если **R вырос значительно** (+0.1+) — tool calls / RAG помогают находить кросс-файловые контексты, без которых юрор слеп
- Если **FPR упал** — ProblemDeduplicator и Validation sub-processor режут шум
- Если **дельта мала** — улучшения в v1 надо тестировать в обоих режимах независимо (промпт-changes юрор-mode, pipeline-changes — full)

## Voltage для v1 (вход в W17-3)

См. `reports/baseline_juror_analysis.md` § Гипотезы. Краткая выжимка:
1. Добавить `category` в outputSchema (упрощает матчинг и пост-фильтрацию)
2. Точечный few-shot на реальных ARCH/PERF/SEC из train split (главное)
3. Hard-gate против "удаление = баг" и стилевых FP
4. Severity-калибровка через ROC threshold

После полного baseline пункты могут измениться — приоритизация будет по slabosti полного rewAI, а не только juror.
Latency: juror ~9.2s avg/PR; full ~116.6s avg/PR.
Latency: juror ~9.2s avg/PR; full ~116.9s avg/PR.
Latency: juror ~9.2s avg/PR; full ~121.9s avg/PR.
Latency: juror ~9.2s avg/PR; full ~120.5s avg/PR.
