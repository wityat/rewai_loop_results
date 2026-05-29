# Agent v1 — Specification

**Versioned change** относительно baseline `rewAI 3.6.1` (commit `09fc9cef055`, релиз 2026-04-13).

**Цель**: первая итерация улучшенного агента. **Не переписываем rewAI** — форкаем промпты + добавляем тонкий wrapper-слой. Гипотезы выбраны точечно по диагностике главы P0-7b (50 % cross-juror disagreement лежат на границе ARCHITECTURE/BUG/CORRECTNESS ↔ STYLE) и P0-7c (321 defect-findings жюри на 29 PR — карта реальных слабостей baseline-промптов).

---

## 0. Что меняется и почему — 1 страница

Три точечных улучшения. Каждое адресует одну конкретную диагностированную слабость.

| # | Улучшение | Какую слабость лечит | Источник диагностики |
|---|-----------|----------------------|----------------------|
| 1 | **Self-Reflection wrapper** перед публикацией | Юроры на v2/v3 нашли 158-227 singletons-стилевых noise в комментариях rewAI baseline | P0-7c: GLM пометил `verdict=reclassified→STYLE` на 30%+ исторических комментариях |
| 2 | **Data-driven uncertainty thresholds** (ROC) | `0.3 / 0.5` хардкод в rewAI без обоснования | speech.md, originalLLM.md `explanations.md`, baseline `application.yml` |
| 3 | **Few-shot из реальных кейсов** (train split) | Синтетические примеры в DetailedReview/FirstView не калибруют модель на стек проекта (Python ML / Go microservices) | rewAI 3.6.1 prompts: `ReviewDetailedPrompt.md`, `ReviewFirstViewPrompt.md` |

**Принцип**: «не больше замечаний, а меньше шума, больше доверия» (CR-Bench 2025, speech.md slide 6).

---

## 1. Скоуп v1

### 1.1 Что входит в v1

- Форк двух главных промптов rewAI:
  - `agent_v1/prompts/detailed_review_v1.md` — `ReviewDetailedPrompt.md` + few-shot из train split + Self-Reflection-секция
  - `agent_v1/prompts/first_view_v1.md` — `ReviewFirstViewPrompt.md` + Self-Reflection-секция
- **Self-Reflection wrapper** — Python-обёртка над выходом агента; для каждого `Problem` запрашивает у того же backbone-модели вердикт «is this a real defect by protocol §2.1?» → drop, если ответ `style/uncertain`.
- **Threshold tuner** — скрипт `agent_v1/thresholds.py`: на тестовом прогоне rewAI baseline + ground truth из `main_jury_truth_v3.jsonl` строит ROC и выбирает оптимальный F0.5 (precision-priority).
- **Train/test split** golden dataset: 21 train PR / 8 test PR, stratified по `language × change_type × size`, deterministic seed 42, persistence в `golden_dataset/{train,test}.jsonl`.
- **Few-shot extractor** — скрипт `agent_v1/few_shot.py`: из train-split берёт top-N findings с `confidence ≥ 0.85` и `is_defect=True` per category (BUG/SECURITY/PERFORMANCE/ARCHITECTURE), форматирует в few-shot блок, инъектирует в промпты.
- **End-to-end runtime** `agent_v1/runtime.py`: candidate → backbone → reflection → filter → output (формат rewAI `Problem`, совместим с harness).

### 1.2 Что НЕ входит в v1 (отсюда — v2)

- Layered pipeline (статика → LLM) — оставлен для v2 P1-4
- Domain-specific правила — после диагностики v1
- RAG / fine-tuning — speech.md Q&A прямо это исключает («prompt engineering more iterative path»)
- Изменения runtime архитектуры rewAI (Kafka, Bitbucket-вебхуки) — v1 это **только prompt-level**

---

## 2. Backbone-модель

**Дефолт: GigaChat-2-Max** — тот же, что у rewAI 3.6.1, для **честного prompt-only сравнения**. Это критично: иначе мы измеряем «другая модель», а не «другой промпт».

**Альтернатива (только если дед-таймер не успевает)**: Claude Opus 4.7 как backbone — даёт более чистый upper-bound и одновременно показывает, что инфраструктура агента modular. Но это уже **другой эксперимент** (cross-model), не head-to-head «v1 prompts vs rewAI prompts on same model».

Решение: **GigaChat-2-Max default**, оба варианта пишем в текст.

---

## 3. Train/test split

**Стратификация**:
- `language`: python (18) + go (11) → train сохраняет ту же пропорцию
- `change_type`: feature (13) / test (6) / bugfix (4) / refactor (2) / chore (1) / unknown (3)
- `size`: XS (3) / S (9) / M (4) / L (5) / XL (8)

**Правило отбора**:
- Test = 8 PR (~28%): по 1 из каждой `(language, change_type)`-страты приоритетом на largest по size + most_human_comments. Гарантирует репрезентативность.
- Train = 21 PR оставшиеся.
- Hash-based deterministic (seed=42), persist в `golden_dataset/train.jsonl` + `test.jsonl`.

**Зачем**: P1-2 head-to-head гонится на test split, чтобы избежать data leakage from few-shot extraction.

---

## 4. Self-Reflection design

```
┌──────────────────┐    Problem[]     ┌──────────────────────┐
│  rewAI v1 prompt ├─────────────────▶│  Reflection wrapper  │
│  (DetailedReview)│                  │  per-Problem prompt  │
└──────────────────┘                  └──────┬───────────────┘
                                              │ keep / drop / downgrade
                                              ▼
                                        Problem[]_filtered
```

**Per-Problem reflection prompt** (≤ 800 tokens):

```
You are reviewing a candidate code review finding for accuracy.

[PROTOCOL §2.1 + §2.2 — defect definition + NOT-defect rules, ~400 tokens]

The agent flagged:
  file: {file}
  line: {line}
  severity: {severity}
  category: {category}
  reason: {reason}
  excerpt:
    {±5 lines around the line}

Decide one of:
  KEEP    — the flagging is a real defect per §2.1
  DROP    — this is style-only / non-defect per §2.2
  DOWNGRADE — keep but lower severity by one step

Return JSON: {"decision": "KEEP" | "DROP" | "DOWNGRADE", "reason": "..."}
```

**Implementation**:
- Same backbone (GigaChat-2-Max) — keeps cost flat
- Temperature = 0
- Sequential (no parallelism in v1) — keeps complexity low
- Cache per `(pr_id, file, line, reason_hash)` — если дёргается несколько раз на одном finding, не платим лишнее

**Expected effect** (по диагностике v3): drop ≈ 15-25% finding'ов, переводя их из «STYLE/reclassified» в `verdict=rejected` пре-публикации. То есть прямо адресует disagreement-кластеры границы ARCH/BUG ↔ STYLE.

---

## 5. Threshold tuning

**Вход**:
- `runs/rewai_baseline.jsonl` (тогда когда P0-6 закрыт; rewAI на selection.jsonl)
- `golden_dataset/main_jury_truth_v3.jsonl` (ground truth)

**Выход**: `agent_v1/calibration.json` со строкой `{"confidence_threshold": float, "f05_at_threshold": float}`.

**Алгоритм** (`agent_v1/thresholds.py`):
1. Match rewAI findings против GT (через harness matching).
2. Для порога `t` ∈ [0.0, 0.05, 0.1, ..., 0.95]: посчитать (TP, FP, FN), → P, R, F0.5.
3. Argmax F0.5 → оптимальный порог.
4. Записать calibration.json + nice ROC plot в `reports/P1_threshold_roc.png`.

Получим «эмпирически обоснованный порог», заменяем `0.3 / 0.5` хардкоды в новых промптах ссылкой на этот calibration.

**Caveat для thesis**: train/test split — порог калибруется на TRAIN, оценивается на TEST (no leakage).

---

## 6. Few-shot extractor

**Вход**: `golden_dataset/train.jsonl` (21 PR), `jury_main_truth_v3.jsonl` (filtered к train PR ids).

**Алгоритм**:
1. Из multi-juror кластеров (где ≥2 юрора согласились что defect): отфильтровать с `confidence_final ≥ 0.85`.
2. Группировать по `category`.
3. Для каждой категории взять top 2 (по avg confidence): итого 8 examples (4 cat × 2).
4. Каждый example = `{language, code_excerpt (±10 lines), reason (1 sentence), severity, category}`.
5. Форматировать в Markdown few-shot блок:
   ```
   ## Real defect example #1 — SECURITY/MAJOR (Python)
   ```python
   <excerpt>
   ```
   Why it's a defect: <reason>
   ```
6. Инъектировать в `detailed_review_v1.md` секцию `<!-- FEW_SHOT_EXAMPLES -->`.

**Caveat**: примеры берутся ТОЛЬКО из train split → test остаётся unseen.

---

## 7. Файловая структура

```
agent_v1/
├── SPEC.md                           # этот файл
├── prompts/
│   ├── detailed_review_v1.md         # форк rewAI ReviewDetailedPrompt.md + few-shot блок
│   ├── first_view_v1.md              # форк rewAI ReviewFirstViewPrompt.md + Self-Reflection inline
│   └── reflection.md                 # per-Problem reflection prompt
├── splits.py                         # train/test split с stratification
├── few_shot.py                       # extractor → injects блок в prompts
├── thresholds.py                     # ROC tuning → calibration.json
├── runtime.py                        # candidate → backbone → reflection → output
└── calibration.json                  # outcome of thresholds.py (gitignored, voluntary)
```

---

## 8. Test plan (P1-2, head-to-head)

1. Прогнать **baseline** (rewAI 3.6.1, original prompts, default thresholds) на `test.jsonl` → `runs/rewai_baseline_test.jsonl`.
2. Прогнать **v1** (forked prompts + reflection + tuned threshold) на тот же `test.jsonl` → `runs/agent_v1_test.jsonl`.
3. Прогнать harness:
   - `validate-jury` style: оба run против `main_jury_truth_v3.jsonl[test PRs]`
   - Метрики: Precision / Recall / FPR / Severity Accuracy / Latency, per-category breakdown
4. Bootstrap CI на ΔPrecision (paired-bootstrap, 10000 resamples, seed 42).
5. Stat test: H0 «v1 не лучше baseline по Precision» против one-sided H1.
6. Output: `reports/P1_headtohead_v1.md`.

**Acceptance criteria для v1**:
- ΔPrecision ≥ +5pp (one-sided p < 0.05) **или**
- ΔFPR ≤ -5pp (один из двух)
- Recall не хуже baseline_recall − 5pp (не «удалили всё чтоб precision вырос»)
- Severity Accuracy ≥ baseline (не должно ухудшиться)

Если v1 не проходит — анализ диагностики, v2.

---

## 9. Связь с тезисом

P1-1 — это **первая итерация петли** (главный нарратив ВКР):

```
P0 (offline ground truth) → diagnostic patterns (P0-7b) →
P1-1 (targeted prompt fix) → P1-2 (re-measure) →
P1-3 (W1 survey baseline) → P1-6 (deploy v1) → P1-8 (W2 measure) → ...
```

Текстовые блоки для главы 4 берутся напрямую отсюда: §0 (мотивация), §3 (валидность через split), §4-6 (улучшения как PromptOps changeset), §8 (статистическая методика сравнения).

---

## 10. Дедлайн

Спека замораживается: **2026-04-30** (среда).
Реализация v1 + threshold tuning + few-shot extraction: **2026-05-04** (понедельник).
Head-to-head P1-2: **2026-05-06** (среда).

После P1-2 — деплой v1 в кластер ≤ 14 мая (хард).
