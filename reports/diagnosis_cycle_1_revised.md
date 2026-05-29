# Diagnosis — Cycle 1 (revised, 2026-05-13)

> **Зачем revised**: первая итерация диагноза (`continuous_loop.md` §2.2) была неполной — мы сразу прыгнули в IMPROVE с bundle из 3 гипотез (reflection + threshold + few-shot), не зафиксировав ablation-план. По итогу подтверждена 1 из 3, остальные либо в trade-off либо вообще не измерены. Plus всплыли методологические дыры: juror тестирует только 1 промпт из 5, full pipeline регрессирует на v5, baseline run2 compromised infra-restart'ом.
>
> Revised фиксирует **актуальный** список слабостей с приоритетом на основе **всех** имеющихся данных (Cell-matrix v3+v5, cross-model 7 моделей, per-PR per-category breakdown, bootstrap CI). Это вход для Cycle 1.5 (ablation pass) и Cycle 2 (новые prompt-improvements).

## 1. Входные данные

- `reports/llm_judge_rewai_baseline_juror_v5_metrics.json`
- `reports/llm_judge_rewai_baseline_full_v5_run1_metrics.json` (run2 compromised — исключаем, см. §3.3)
- `reports/llm_judge_agent_v1_juror_v5_metrics.json` (Cell 3)
- `reports/llm_judge_agent_v1_juror_noreflect_v5_metrics.json` (Cell 4)
- `reports/llm_judge_agent_v1.1_juror_v5_metrics.json` (v1 + threshold)
- `reports/llm_judge_agent_v1_full_v5_run1_metrics.json` (Cell 5, corrected rerun)
- `reports/llm_judge_crossmodel_{claude-opus,codex-gpt-5,deepseek-v4,gigachat-2,gigachat-2-max,glm-4-6,qwen-3-5}_{original,v1}_metrics.json`
- `reports/bootstrap_ci_v3.md`
- `reports/v5_dataset_expansion.md`
- `agent_v1/SPEC.md` (гипотезы v1)

## 2. Статус заявленных гипотез v1

| # | Hypothesis | Status | Доказательство |
|---|---|---|---|
| H1 | Self-Reflection wrapper убирает stylistic noise (CR-Bench claim: less noise → more trust) | ❌ Не подтверждено | Cell 3 (reflect=on) vs Cell 4 (reflect=off): ΔP=+0.015, ΔR=-0.010. Recall падает на ту же величину что precision растёт → trade-off, не «убирает noise» |
| H2 | Threshold ≥0.75 (ROC-tuned) лучше хардкода 0.3/0.5 | ✅ Подтверждено | v1.1 vs Cell 3: ΔP=+0.063 (juror, 0.111→0.174), ΔR=0. Robust один-сторонний выигрыш, recall стабилен |
| H3 | Few-shot из real-cases калибрует модель на стек проекта | ⚪ Не измерено | Bundled с reflection + tool-confidence-gate в Cell 3/4. Изолированного замера «baseline FirstView + только few-shot» нет |

**Итог**: из 3 гипотез одна верифицирована, одна опровергнута, одна не измерена. **Только threshold-tuning заслуживает остаться в Cycle 2 без переоценки.**

## 3. Методологические дыры

### 3.1 H-1: Juror тестирует только `ReviewFirstViewPrompt`

`harness/run_rewai_juror.py:510` — `default=Path("harness/rewai_prompts/ReviewFirstViewPrompt.md")`. `run_agent_v1_juror.py:181` — `default=Path("agent_v1/prompts/first_view_v1.md")`.

rewAI Spring pipeline имеет 5 sub-processors с отдельными промптами:
- `ReviewFirstViewSubProcessor` ← **только этот в juror**
- `ReviewDescriptionSubProcessor`
- `DetailedReviewSubProcessor` ← основной источник inline-findings в full
- `CodeGenerationSubProcessor`
- `CustomerInstructionSubProcessor`

**Impact**: все наши juror P/R = **только FirstView**. Утверждение «v1 даёт +9pp в juror» = эффект на FirstView, **не на Detailed**, **не на остальные**.

v1 SPEC §1.1 заявлял изменения в **обоих** FirstView + Detailed. Detailed-v1 в изоляции не замерен ни разу.

### 3.2 H-2: Cell 5 (full v1) регресс на v5 не объяснён

Данные v5 (52 PR):
- baseline full run1: P=0.066, R=0.046 (TP=9, FP=128, FN=187, predicted=137 comments / 34 active PRs)
- v1 full run1: **P=0.023, R=0.015** (TP=3, FP=127, FN=193, predicted=130 / 24 active / 28 silent PRs)

v1 публикует тот же объём комментов (~130) но:
- **silent на 28 PR** (vs 18 у baseline) — на этих PR пайплайн ничего не публикует
- на оставшихся 24 PR — **5.4 comments/active vs 4.0 у baseline** (концентрирует больше)
- **конверсия TP**: 2.3% у v1 vs 6.6% у baseline (×3 hit)

Качественный анализ на одном PR (`gitlab:art2!19`):
- baseline: «...неясно, какие именно тесты проводятся» → **defect-flag**, actionable
- v1: «Обновлён механизм. Проверяется наличие `_train_dataset_url`. Предотвращается потенциальное исключение» → **change-observation**, not actionable

Гипотеза: v1-промпт с few-shot из train-split **сдвинул output style** с «defect-spotting» на «change-observation» style. LLM-judge не матчит observation с jury defect-list.

**Impact**: цифры численно корректны (parser в `parse_dryrun_jsonl` правильно фильтрует summary/description/latency), но **семантический сдвиг output**'a v1 — реальная причина регрессии. P/R-падение **отражает реальное снижение actionability**, не артефакт измерения.

### 3.3 H-3: baseline_full_v5_run2 compromised

`runs/rewai_baseline_full_v5_run2.jsonl` (13 May 04:24) — 37 silent PRs из 52 vs 18 у run1. Все diff'ы в одну сторону (r1>r2). Прогон попал в окно helm-upgrade'ов v16→v17 — dryrun-pod рестартил, листенер с `auto.offset.reset=latest` пропустил webhook'и. **22 PR утерялись в run2.**

Метрики run2 (P=0.079, R=0.026) — артефакт infrastructure failure. **Использовать только run1 как valid baseline.** Run3 после стабильного v18 — TODO.

### 3.4 H-4: v1 как bundle, ablation отсутствует

v1 = {few-shot block + Self-Reflection wrapper + tool→confidence gate + (опционально) threshold ≥0.75}. Тестировано:
- Cell 3 = bundle FULL (few-shot + reflection + gate)
- Cell 4 = bundle MINUS reflection
- v1.1 = bundle FULL + threshold

Изолированных замеров:
- ✅ Reflection isolated: Cell 3 vs Cell 4 → H1 опровергнут
- ✅ Threshold isolated: v1.1 vs Cell 3 → H2 подтверждён
- ❌ Few-shot isolated: **нет** замера

Без few-shot-only juror'а мы не знаем, какой % из v1-эффекта в juror (+9pp в Cell 4 vs Cell 1) — это few-shot, а какой — tool-gate.

## 4. Cross-model данные (только juror-mode)

| Backbone (prod-eligible) | Baseline P/R | v1 P/R | ΔP | ΔR | Заметка |
|---|---:|---:|---:|---:|---|
| **GigaChat-2** | 0.008 / 0.015 | 0.009 / 0.020 | +0.001 | +0.005 | dno; v1 marginal |
| **GigaChat-2-Max** *(prod)* | 0.035 / 0.041 | 0.036 / 0.010 | +0.001 | **-0.031** | v1 разрушает recall |
| **Qwen-3-5** | 0.090 / 0.102 | 0.097 / 0.066 | +0.007 | **-0.036** | v1 жертвует recall |
| **DeepSeek-V4** | 0.052 / 0.092 | 0.092 / 0.082 | **+0.040** | -0.010 | v1 нужен — почти ×2 P, R стабилен |

**Backbone analysis**:
- GigaChat (current prod) — статистически в потолке P≈0.035-0.040 независимо от промпта
- v1 prompts работают **по-разному на разных моделях**: ломают GigaChat, нейтральны/слабо для Qwen, полезны для DeepSeek
- Гипотеза причины: tool-confidence-gate в v1 промпте предполагает что модель умеет работать с tools. GigaChat-2-Max+tools → быстро упирается в context (см. §3.2). DeepSeek — умнее в tool-use, выигрывает от gate. Эту гипотезу надо проверить отдельно (Cycle 2 кандидат).

## 5. Diagnosis-driven priorities for Cycle 1.5 (ablation pass)

| Rank | Слабость | Evidence | Действие | Pred. ΔP / ΔR | Effort | Risk |
|---|---|---|---|---|---|---|
| 1 | Few-shot effect не изолирован (H-4) | Cell 4 = few-shot+gate bundled | juror с baseline + только few-shot block (без gate, без reflection) | если ΔP > 0 — few-shot тащит, иначе tool-gate тащит | 1 день | Low |
| 2 | Detailed prompt не замерен (H-1) | run_rewai_juror.py 510 default = FirstView | `harness/run_rewai_juror.py --prompt-file=harness/rewai_prompts/ReviewDetailedPrompt.md` + аналог для v1 | reveals — Detailed-v1 регрессирует или нет | 1 день | Low |
| 3 | Full pipeline регрессия — content-shift гипотеза (H-2) | art2!19 пример | Ручная классификация 20 v1 + 20 baseline findings: defect-spot / change-observation / mixed | если v1 >50% observation — гипотеза подтверждена | 0.5 дня | Low |
| 4 | run2 compromised baseline (H-3) | 22 silent PRs | Прогнать `rewai_baseline_full_v5_run3.jsonl` после стабильного v18 | clean baseline-full reference | 2 часа (sleep + script) | Low |
| 5 | Backbone ceiling (cross-model §4) | GigaChat P~0.035 ceiling | Decision: либо pilot Qwen/DeepSeek в dryrun (Cycle 3), либо явно «методика scope=prompt-engineering, backbone = parameter, не intervention» | подтвердить какая модель = upper-bound по prod | 5-7 days OR 0.5 days docs | Medium / Low |
| 6 | Loop scope ambiguity (UX bundle v16 = код, не промпт) | conversation 13 May | Формализовать `continuous_loop.md` §1.4: «loop scope = prompt-engineering iterations». v16 UX = parallel code-track artifact (backlog ticket для rewAI team) | clarity for ВКР narrative | 1 день | Low |

## 6. Action plan recommendation

**Cycle 1.5 = rank 1-4 + 6** перед защитой. Все cheap (< 1 неделя суммарно), отвечают на ключевые методологические вопросы Cycle 1. Rank 5 — либо в Cycle 3 (если время позволит), либо документируется как «proposed next cycle» в дискуссионной главе.

**Cycle 2 = v16 UX bundle** (currently in-flight, deploy 17 мая) переименовать в **«parallel code-track artifact»**. Это не нарушает методику loop'а — это **демонстрация интерфейса loop ↔ backlog**: loop диагностирует UX-проблему → выпускает ticket → команда rewAI исполняет в коде → loop замеряет результат (Δtrust через survey W1↔W2). Loop не делает код, но **управляет приоритетами для команды**.

**Cycle 2 (настоящий prompt-improvement)** — TBD по результатам Cycle 1.5. Кандидаты на IMPROVE:
- ⚪ Если ablation покажет threshold = единственный driver — упростить v1 до «baseline + threshold» (drop few-shot, drop reflection)
- ⚪ Если Detailed-v1 регрессирует в juror — пересмотреть `detailed_review_v1.md` (особенно убрать «used tools проактивно» если GigaChat в tool-loop)
- ⚪ Если content-shift гипотеза подтверждена — переписать v1-промпт чтобы output формулировался как defect-claim, не как change-observation

## 7. Open questions (требуют user decision до Cycle 1.5 execute)

1. **Scope ВКР по промптам**: оставляем loop на FirstView+Detailed (то что v1 формально менял), или включаем все 5 sub-processor промптов?
2. **Backbone exploration**: запускаем Qwen/DeepSeek pilot до 25 мая (Cycle 3 как executed), или документируем как proposed?
3. **v17 мая deploy**: рассматриваем как parallel code-track artifact (per rank 6), или останавливаем чтобы не контаминировать W1↔W2 baseline?

---

**Status**: Draft 2026-05-13. Утверждение после user-review → переходим в writing-plans для Cycle 1.5 implementation plan.
