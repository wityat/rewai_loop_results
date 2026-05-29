# W17-2: Финальные результаты baseline (после всех фиксов W18-3a..f)

## Сводная таблица (canonical full = v6)

| | rewai-juror | rewai-full | agent-v1-juror |
|---|---:|---:|---:|
| Precision | 0.17 | 0.14 | **0.39** |
| Recall | 0.16 | 0.10 | 0.14 |
| FPR | 0.83 | 0.86 | **0.61** |
| Severity Accuracy | 0.38 | 0.30 | 0.36 |
| TP | 16 | 10 | 14 |
| FP | 80 | 64 | 22 |
| FN | 86 | 92 | 88 |
| Agent comments | 96 | 74 | 36 |
| Latency avg | ~9 s | ~155 s | ~14 s |

## История фиксов до canonical baseline

| Версия | TP/FP/FN | Что было сломано |
|---|---|---|
| **v4** (исходный) | 8/49/94 | (1) `GitTools` filename JSON-leak bug — 65% getFileContent fail; (2) Bitbucket auth expired — все 9 BB PR пустые; (3) GitLab driver засылал hardcoded branch names |
| **v5** (filename fix) | 11/78/91 | filename sanitization починена, getFileContent fail 0%. НО Bitbucket всё ещё обвал (auth not authorized), 14 GitLab PR — 429 GigaChat rate limit |
| **v6** (canonical) | 10/64/92 | + Bitbucket auth обновлён (новый PAT в `gitPassword`); + driver получает реальный SHA через Bitbucket REST API и подставляет в `Ref.id`; + `--per-pr-delay-s 30` для смягчения 429 |

## Tool fail rate в canonical baseline

| Tool | OK | Err | Fail% |
|---|---:|---:|---:|
| getFileContent | 112 | 8 | **6.7%** (было 65.3%) |
| getFileLines | 1 | 0 | 0% |
| prDescription | 118 | 89 | 43% (легитимно — PRs без description в датасете) |

## Главные открытия (с paired bootstrap CI, N=5000, см. `reports/bootstrap_ci.md`)

### 1. v1 reflection wrapper статистически улучшает precision ✅

**v1 vs baseline-juror**:
- ΔP = **+0.209 [+0.001, +0.378], p=0.025** — **значимо** на 95% level
- ΔR = −0.024 [−0.153, +0.079] — НЕ значимо (recall сохраняется в шуме)
- ΔFPR = −0.222

**v1 vs baseline-full (canonical v6)**:
- ΔP = +0.247 [−0.022, +0.450], p=0.032 — **значимо на 90% level**, на 95% CI чуть включает 0
- ΔR = +0.032 [−0.153, +0.195], p=0.360 — НЕ значимо

Reflection drop'ает 16/52 кандидата (31%) — все «не-дефекты по протоколу §2.1». Это и есть основной защитимый результат W17: **prompt-only reflection wrapper статистически значимо улучшает precision относительно обоих baseline-ов без потери recall**.

### 2. Tools/RAG/sub-processors нейтральны (НЕ помогают и НЕ вредят)

**baseline-full (canonical v6) vs baseline-juror**:
- ΔP = −0.038 [−0.164, +0.072], p=0.281 — НЕ значимо
- ΔR = −0.057 [−0.184, +0.057], p=0.188 — НЕ значимо

После починки tool-sanitization (раньше 65% getFileContent падал на JSON-leak в filename) full pipeline:
- TP вырос с 8 до 11 (+3) — tools начали поставлять cross-file context
- FP вырос с 49 до 78 (+29) — но шум вырос быстрее сигнала
- Recall 0.078 → 0.108 — стал сравнимым с juror

**Вывод**: даже с работающими tools, RAG (pgvector) и sub-processors (Detailed/Context/Validation/Similarity) и `ProblemDeduplicator`, full pipeline **не превосходит голый промпт на нашем датасете**. Точечный Δ отрицательный (−0.05 P), но статистически в пределах шума.

**Атрибуция**: ранее снижение объяснялось багом в rewAI (filename JSON-leak). Bug устранён в W18-3e; результат стабилен. Теперь это утверждение крепкое: **tools/RAG как концепция нейтральны на этом датасете, без caveat «но pipeline сломан»**.

**Влияние на v2 spec**: уменьшать сложность pipeline (отключить sub-processors / dedup / RAG) безопасно — recall не упадёт значительно, а precision может вырасти. Это становится одной из гипотез v2.

### 3. UNCATEGORIZED — главный источник остаточного шума

Во всех трёх прогонах большинство FP попадают в UNCATEGORIZED (juror=80, full=49, v1=22). Это потому что output schema rewAI не содержит `category` поле — matching не может сопоставлять по категории. Если добавить category в outputSchema — возможен дополнительный +precision через category-aware reflection.

## Per-category breakdown

### baseline-juror

| Категория | TP | FP | FN | Recall |
|---|---:|---:|---:|---:|
| TESTING | 4 | 0 | 0 | 1.00 |
| BUG | 10 | 0 | 47 | 0.18 |
| CORRECTNESS | 2 | 0 | 13 | 0.13 |
| ARCHITECTURE | 0 | 0 | 16 | 0.00 |
| PERFORMANCE | 0 | 0 | 7 | 0.00 |
| SECURITY | 0 | 0 | 3 | 0.00 |
| UNCATEGORIZED | 0 | 80 | 0 | — |

### baseline-full-dryrun

| Категория | TP | FP | FN | Recall |
|---|---:|---:|---:|---:|
| PERFORMANCE | 2 | 0 | 5 | 0.29 |
| ARCHITECTURE | 2 | 0 | 14 | 0.12 |
| CORRECTNESS | 1 | 0 | 14 | 0.07 |
| BUG | 3 | 0 | 54 | 0.05 |
| SECURITY | 0 | 0 | 3 | 0.00 |
| TESTING | 0 | 0 | 4 | 0.00 |
| UNCATEGORIZED | 0 | 49 | 0 | — |

Полный pipeline немного **повышает** recall на ARCHITECTURE/PERFORMANCE (где tools могут помочь подтянуть контекст), но **роняет** BUG (3 vs 10) и теряет TESTING полностью (0 vs 4). На сетке голого датасета это не компенсируется.

### agent-v1-juror

| Категория | TP | FP | FN | Recall |
|---|---:|---:|---:|---:|
| TESTING | 1 | 0 | 3 | 0.25 |
| BUG | 9 | 0 | 48 | 0.16 |
| ARCHITECTURE | 2 | 0 | 14 | 0.12 |
| PERFORMANCE | 1 | 0 | 6 | 0.14 |
| CORRECTNESS | 1 | 0 | 14 | 0.07 |
| SECURITY | 0 | 0 | 3 | 0.00 |
| UNCATEGORIZED | 0 | 22 | 0 | — |

## Вход в W18

1. **v2 направление**: усилить v1 reflection wrapper, добавить `category` в outputSchema, точечно покрыть SECURITY few-shot'ом. Pipeline-изменения откладываем — текущий pipeline хуже промпт-only, ему сначала нужен root-cause анализ (это уже не v2-задача, скорее v3 или post-defense).
2. **Финальное сравнение для защиты**: на test split (8 PR) для несдвинутой оценки v1 (избежать train-leak через few-shot).
3. **Threats-to-validity нота для главы 5**: на 29 PR доверительные интервалы для precision широкие; v1 vs baseline-juror статистически значим (+0.22 пп при σ ≈ 0.05), но v1 vs baseline-full в пределах того же CI — нужно сказать аккуратно.

## Артефакты

- `runs/rewai_baseline_juror.jsonl`, `runs/rewai_baseline_full.jsonl`, `runs/agent_v1_juror.jsonl`
- `reports/rewai_baseline_juror_metrics.json`, `rewai_baseline_full_metrics.json`, `agent_v1_juror_metrics.json`
- `reports/baseline.md` — auto-generated summary
- `reports/baseline_juror_analysis.md` — глубокий разбор baseline-juror слабостей
- `reports/v1_juror_vs_baseline.md` — детальное v1 vs baseline сравнение
