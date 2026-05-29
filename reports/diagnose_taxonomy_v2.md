# Diagnose Taxonomy v2 — Cycle 1 (demonstrable)

**Дата**: 2026-05-19
**Методология**: ETGPO Algorithm 1 ([arxiv 2602.00997](https://arxiv.org/abs/2602.00997)) + Promptimizer cluster-summary framing ([arxiv 2510.09009](https://arxiv.org/abs/2510.09009)) + Husain-Shankar error-analysis pipeline + Vanderbilt Prompt Pattern Catalog ([arxiv 2302.11382](https://arxiv.org/abs/2302.11382)).

**Источники сигналов** (полный input data set):

| # | Источник | Volume | Тип |
|---|---|---|---|
| **S1** | W1 Q16 open-text complaints | 6 specific complaints (n=6 respondents) | ★★★★★ |
| S2 | W1 Q17 open-text feedback | 1 (positive) | ★★★ |
| S3 | W1 numerical Q6-Q15 | 6-7 respondents | ★★★★ |
| S4 | Cell-matrix v5 (1,2,3,4,5,v1.1) | 6 valid runs on 52 PR | ★★★★★ |
| S5 | Cross-model FirstView v5 | 7 backbones × 2 prompts | ★★★★ |
| S6 | Cross-model Detailed v5 (just measured) | 3 prod-eligible backbones | ★★★★★ |
| S7 | Feedback events DB | 1 actual reply on rewAI + 3 reactions (positive) | ★ |

---

## Taxonomy (10 clusters)

Each cluster: **Evidence** → **Vanderbilt pattern** → **Type** → **ETGPO guidance block** for v2 prompts (если применимо).

### F1: PR description overwriting

**Evidence** (S1): 
- респондент R1: «В PR было описание (вполне нормальное), агент заменил на свое»
- респондент R2: «после нового коммита в пр, описание пра основывается только на последнем коммите»

**Vanderbilt pattern**: N/A (orchestration config issue, не prompt)

**Type**: **orchestration**. Config `DescriptionMode: NEW → APPEND` (см. memory `project_mr_description_update.md`).

**Action for Cycle 1 deploy**: переключить `description: APPEND` в helm values (default уже APPEND с rewAI 3.6.1, но возможно отдельные репо переопределили на NEW).

**Out of prompt redesign scope**.

---

### F2: Cross-pass duplicate findings

**Evidence** (S1):
- респондент R1: «оставил коммент, на него был дан ответ, бот снова дал тот же коммент (так 4 раза)»
- x: «дублирует замечания»

**Type**: **orchestration** (v16 UX bundle уже решает: idempotent latency + report + cross-pass inline dedup).

**Action**: v16 bundle включён в Cycle 1 deploy. Валидация эффекта — через W2 trust delta.

**Out of prompt scope**.

---

### F3: Analyzes unchanged code (FP на стабильных строках)

**Evidence** (S1):
- x: «анализирует то, что не менялось»

**Vanderbilt pattern**: **Context Control** (§IV.E.1 — Context Manager) + **Output Customization** (§IV.B.3).

**Citation**: White et al. 2023, arxiv 2302.11382.

**Type**: **PROMPT**.

**ETGPO guidance block** (для injection в FirstView_v2 + Detailed_v2):

```markdown
## 🚫 ОБЛАСТЬ АНАЛИЗА (Context Manager pattern)

Ты анализируешь ТОЛЬКО изменённые строки в diff и их непосредственный контекст.

**ПРАВИЛО:** Не сообщай о проблемах на строках, которые НЕ присутствуют в diff hunk'е этого PR. Контекст вокруг diff — для понимания, не для рев'юа.

**WRONG (отклонено):**
> «В файле Foo.java, метод getCount() (строка 42, не в diff) не имеет проверки на null. Рекомендую добавить.»

**CORRECT (опубликовать):**
> «В твоих изменениях на строках 47-49 (внутри diff), новый код path обрабатывает userInput без проверки на null перед вызовом .trim() — что приведёт к NPE если поле не заполнено.»
```

---

### F4: Infrastructure-repo context misunderstanding

**Evidence** (S1):
- респондент R3 (DevOps): «Не понимает контекст инфровых реп, пишет чушь»

**Vanderbilt pattern**: **Persona** (§IV.A.4).

**Citation**: White et al. 2023.

**Type**: **PROMPT** (адаптивный persona).

**ETGPO guidance block**:

```markdown
## 🎭 АДАПТИВНАЯ РОЛЬ (Persona pattern)

Распознавай тип репозитория по расширениям файлов в diff и подстраивайся:

| Файлы в diff | Persona | Что критиковать | Что игнорировать |
|---|---|---|---|
| `*.tf`, `*.tfvars` | Terraform engineer | resource dependencies, lifecycle | code-style, naming |
| `*.yaml` в `helm/` / `k8s/` | Helm/k8s engineer | template syntax, value references, security context | переменные имена, шаблонизация |
| `Dockerfile` | container engineer | layer caching, security, image size | inline comments |
| `*.java/*.py/*.go` | software engineer | logic, contracts, NPE, race | (стандарт) |
| `*.md`, `*.txt` | technical writer | broken links, factual claims | grammar |

**ПРАВИЛО:** Если в diff только infra-файлы — НЕ применяй паттерны review исходного кода. Сообщи про конфиг-issues, не про «отсутствие тестов» или «нарушение SOLID».

**WRONG (для helm chart):**
> «Этот ConfigMap нарушает Single Responsibility Principle.»

**CORRECT (для helm chart):**
> «Values `replicaCount` в `values.yaml:24` не имеет default — pod упадёт если override не задан. Добавь default = 1.»
```

---

### F5: Latency-comments on errors

**Evidence** (S1):
- респондент R4: «в случае ошибок не имеет смысла добавлять комментарии о времени затраченного агентом на ревью»

**Type**: **code-level fix** (Spring `WebhookController` / `LatencyPredictor`).

**Action**: skip latency-comment publication if exception in review chain. Не в Cycle 1 — backlog для команды rewAI.

**Out of prompt scope**.

---

### F6: Generic-only output, no detailed findings

**Evidence** (S1):
- респондент R5: «вижу что агент пока только предоставляет общие сведения о MR, деталей и полезных комментариев не видела» («возможно это не тот агент»)

**Type**: подозрительно: **orchestration** или **prompt-output-pattern**.

**Возможные причины**:
- (a) `DetailedReviewSubProcessor` не fires на её репо (per-repo `reviewer-config.yml` отключил DETAILED mode)
- (b) Severity filter `MAJOR` отрезает все findings (default `severity_type: ["MAJOR"]` per application.yml line 24)
- (c) v1-промпт в её случае публикует только REPORT-block (общая сводка) без inline findings — что согласуется с H5 «v1 publishes change-observations not defect-spots»

**Action**: проверить `reviewer-config.yml` на её репо + check prod logs на её PR'ах за W1 период. Если severity filter — это **главный recall ceiling** (jury distribution 60% MINOR / 30% MAJOR — pipeline отрезает 70% потенциальных findings).

**Out of prompt scope** (config/log audit нужен), но даёт **сильный hint**: severity filter — единственный самый влиятельный config knob.

---

### F7: Low actionability / vague wording

**Evidence** (S3 numerical):
- Q7 «Usefulness»: 67% «равно поровну с шумом», только 17% «чаще полезны»
- Q8 «Actionability»: 33% «общие, требуют переформулирования», 33% «половина конкретны»
- **Q9 acceptance: 50% = 0% applied** (ни одной правки не внесли)

**Vanderbilt pattern**: **Template** (§IV.B.1) — фиксированная структура output.

**Citation**: White et al. 2023.

**Type**: **PROMPT**.

**ETGPO guidance block**:

```markdown
## 📋 СТРУКТУРА КАЖДОГО FINDING'A (Template pattern)

Каждый твой finding ОБЯЗАТЕЛЬНО содержит три элемента в этом порядке:

1. **ЧТО ИЗМЕНИТЬ** (action verb + конкретное место): «Замени `data.split()` на `data.split(maxsplit=1)` в `parser.py:42`»
2. **ПОЧЕМУ это проблема** (concrete risk): «текущий вариант создаёт unbounded список — на большом input уйдёт в OOM»
3. **КАК проверить** (verifiable trigger): «добавь тест с input >1MB; в текущей версии возникнет MemoryError»

Без любого из трёх элементов — **НЕ публикуй**.

**WRONG (отклонено — нет action verb):**
> «Эта функция может вызвать проблемы с производительностью.»

**WRONG (нет concrete risk):**
> «Рассмотри использование generator вместо list comprehension.»

**CORRECT:**
> «**ЧТО**: замени `[parse(x) for x in items]` на `(parse(x) for x in items)` в `loader.py:88`. **ПОЧЕМУ**: на больших файлах (>10k items) текущий вариант материализует весь список в памяти, что было причиной OOM в incident INC-T7998. **КАК ПРОВЕРИТЬ**: profile с input >100k items и сравни peak memory.»

**Запрещённые формулировки** (signal-of-low-quality):
- «рассмотри возможность…»
- «может быть полезно…»
- «вероятно стоит…»
- «не уверен, но…»
- «возможно лучше…»
```

---

### F8: Severity miscalibration

**Evidence** (S4 + preliminary):
- baseline v1 severity_accuracy_strict = 0.25 → improved to 1.00 в Cell 5 (signal что severity-discipline в v1 prompt работала, в pipeline отрезалась)
- W1 Q14/Q15: BUG узнаваем как полезный (33%), SECURITY/CORRECTNESS — noise

**Vanderbilt pattern**: **Recipe** (§IV.B.5) — decision rules.

**Citation**: White et al. 2023.

**Type**: **PROMPT**.

**ETGPO guidance block**:

```markdown
## 🚦 КАЛИБРОВКА SEVERITY (Recipe pattern, asymmetric)

**АСИММЕТРИЧНОЕ ПРАВИЛО:** При сомнении выбирай **меньший** severity. Над-severity разрушает доверие быстрее чем под-severity.

| Уровень | Когда применять | Anti-criterion (когда НЕ применять) |
|---|---|---|
| **MAJOR** | Конкретный runtime-сценарий с прямым доказательством в коде → exception/data loss/security breach | Если ты НЕ можешь процитировать строку кода + конкретный input → НЕ MAJOR |
| **MINOR** | Bug который может проявиться, но при типичном usage не сломает | Если в diff есть тест-кейс который этот bug покроет → не репорти как MINOR (тесты сами поймают) |
| **INFO** | Style/clarity issue, контракт явно нарушен но без runtime impact | Если это вопрос личного вкуса → пропусти, не публикуй INFO |

**Default-bias**: 60% твоих findings должны быть MINOR/INFO. Если у тебя >50% MAJOR на PR — это сигнал что ты over-severity calling.

**WRONG (over-severity):**
> «MAJOR: переменная названа неidiomatic, нужно переименовать.»

**CORRECT:**
> «INFO: переменная `tmpStr` лучше переименовать в `parsedToken` для ясности (не блокирует merge).»
```

---

### F9: Backbone bottleneck (Detailed = 0 на GigaChat)

**Evidence** (S6, измерено только что):
- crossmodel_gigachat-2-max_detailed_original: P=0.000, R=0.000, TP=0, FP=81 (бот публикует 81 finding, но **ни один** не матчится с jury)
- Qwen и DeepSeek на Detailed — pending, но на FirstView дают P=0.090 и P=0.052 vs GigaChat 0.035

**Vanderbilt pattern**: N/A (backbone-уровень, не prompt).

**Type**: **DEPLOYMENT DECISION**.

**Action для Cycle 1**: deploy с **Qwen-3-5** (или DeepSeek-V4, по Detailed metrics) вместо GigaChat-2-Max. Это **главный лифт качества** не через prompt.

**Out of prompt redesign scope** — это decision artifact.

---

### F10: Pipeline attenuation v1 prompts

**Evidence** (S4):
- Cell 4 (juror v1 no-reflect): P=0.066, R=0.026
- Cell 5 (full v1 no-reflect): P=0.023, R=0.015
- Δ pipeline: P −0.043, R −0.011 ← v1 эффект **разрушается** в Spring pipeline

**Hypothesis**: ProblemDeduplicator + severity filter `[MAJOR]` + similarity check режут v1-findings потому что v1 пишет много «soft» findings без точечного severity-binding.

**Type**: PROMPT design constraint.

**ETGPO meta-guidance** (применяется ко всем v2-промптам):

```markdown
## 🛡️ PIPELINE COMPATIBILITY

Твой output проходит через Spring sub-processor pipeline:
1. **Severity filter**: оставляются ТОЛЬКО findings с severity ∈ {MAJOR}. Если ты хочешь чтобы finding дошёл до разработчика — он должен **быть MAJOR severity И иметь concrete risk**.
2. **ProblemDeduplicator**: использует semantic similarity (GigaChat embeddings). Если у тебя 2 finding'а на одной строке с похожей формулировкой — оставится один (random).
3. **Similarity check** с previous bot-comments: если уже было похожее, новый skip'нется.

**Implication**: лучше **3 точечных MAJOR finding'а с уникальными формулировками** чем **15 soft INFO finding'ов** — пайплайн отрежет половину последних.
```

---

### F11: Category-specific quality (BUG works, SECURITY/CORRECTNESS noisy)

**Evidence** (S3 W1 Q14/Q15):
- BUG: 33% «самые полезные»; SECURITY: 17% «noisy»; CORRECTNESS: 17% «noisy»; остальные категории не упомянуты.

**Vanderbilt pattern**: **Persona + Context Manager** (§IV.A.4 + IV.E.1).

**Citation**: White et al. 2023.

**Type**: **PROMPT** (category-specific rigor).

**ETGPO guidance block**:

```markdown
## 🎯 КАТЕГОРИЙНЫЕ ПРАВИЛА (Persona pattern, category-specific)

Для каждого finding ты явно классифицируешь категорию. Для **SECURITY** и **CORRECTNESS** действуют ужесточённые правила:

### SECURITY findings — **HIGH-BAR**

Опубликовать SECURITY-finding ТОЛЬКО если:
- Указан конкретный CWE-/CVE-стиль pattern (e.g. «SQL injection», «path traversal», «secret in log»)
- Цитируется КОНКРЕТНАЯ строка кода + вызов / путь данных
- Указан конкретный attack vector (что злоумышленник сделает)

Без всех 3 — НЕ публиковать SECURITY.

**WRONG (SECURITY):**
> «Возможна уязвимость инъекции в этом методе.»

**CORRECT (SECURITY):**
> «SQL injection в `OrderRepo.findByName():42`. Query построен через string concat: `SELECT * FROM orders WHERE name='" + name + "'`. Attacker может передать `name="'; DROP TABLE orders; --"`. Mitigation: `PreparedStatement` с `?` параметром.»

### CORRECTNESS — **CONTRACT-BASED**

Опубликовать CORRECTNESS-finding ТОЛЬКО если:
- Цитируется конкретный нарушенный контракт (interface/docstring/test/PR description)
- Текущая реализация явно не соответствует тому что описано в контракте
- Без контракта НЕ публиковать CORRECTNESS

**WRONG (CORRECTNESS):**
> «Эта функция не делает то, что ожидается.»

**CORRECT (CORRECTNESS):**
> «`UserService.getActiveUsers()` нарушает contract из docstring (line 18-22): "Returns users with last_login within 30 days". Текущая реализация возвращает ВСЕХ user'ов без фильтра по last_login. Тест `test_active_users_filter` упадёт.»
```

---

## Map: Cluster → Action → v2 prompt change

| Cluster | Тип | Действие | В v2 prompt? |
|---|---|---|---|
| **F1** description overwriting | orchestration | Config tweak (DescriptionMode=APPEND) | ❌ |
| **F2** cross-pass dups | orchestration | v16 UX bundle (включено в Cycle 1 deploy) | ❌ |
| **F3** unchanged code | prompt | Context Manager block | ✅ FirstView+Detailed |
| **F4** infra-repo context | prompt | Adaptive Persona block | ✅ FirstView+Detailed |
| **F5** latency on errors | code | Backlog для команды | ❌ |
| **F6** generic-only output | config audit | Per-repo audit + severity filter check | ❌ (но severity audit = critical) |
| **F7** actionability | prompt | Template pattern (3-element structure) | ✅ FirstView+Detailed |
| **F8** severity miscalibration | prompt | Recipe pattern (asymmetric) | ✅ FirstView+Detailed |
| **F9** backbone bottleneck | deploy | **Switch to Qwen или DeepSeek** | ❌ (deployment decision) |
| **F10** pipeline attenuation | prompt meta | Pipeline-compatibility note | ✅ FirstView+Detailed (как preamble) |
| **F11** category-specific rigor | prompt | Persona+Context blocks для SECURITY/CORRECTNESS | ✅ FirstView+Detailed |

**Сумма prompt-changes**: 6 ETGPO guidance blocks (F3, F4, F7, F8, F10, F11) injected в оба v2 prompts.

**Сумма deployment changes**:
- Switch backbone GigaChat-2-Max → **TBD (Qwen или DeepSeek pending Detailed metrics)**
- Verify `description: APPEND` в helm values (F1)
- Include v16 UX bundle (F2)
- Audit severity_type filter в production config (F6)

---

## Next steps (immediate, today 19 May)

1. ✅ **Taxonomy сохранён** (этот документ)
2. **Wait Qwen/DeepSeek Detailed P/R** (matcher running, ETA 1-2h) → decide backbone winner
3. **Draft `agent_v2/prompts/first_view_v2.md`** = `harness/rewai_prompts/ReviewFirstViewPrompt.md` (baseline) + 6 ETGPO guidance blocks
4. **Draft `agent_v2/prompts/detailed_review_v2.md`** = same approach для Detailed
5. **Ablation** в juror на winner backbone: baseline vs v2 (FirstView + Detailed)
6. **Build image**: winner + v2 prompts + v16 UX bundle
7. **Deploy** завтра 20 мая
8. **Open W2 survey** копия W1 в Oprosso

---

## Citations для ВКР главы 3-4

**Mandatory** в этой методике:
- Husain, H. & Shankar, S. (2026). *Evals for AI Engineers.* — error-analysis pipeline backbone
- White, J. et al. (2023). *A Prompt Pattern Catalog.* arxiv 2302.11382 — 16 patterns / 6 categories
- ETGPO: *Error Taxonomy-Guided Prompt Optimization* arxiv 2602.00997 — Algorithm 1
- Promptimizer arxiv 2510.09009 — cluster-summary framing
- AITL arxiv 2510.06674 — data-flywheel architecture (positioning)
- Braun & Clarke (2006). *Using thematic analysis in psychology.* — для qualitative coding (W1 Q16)

**Honest novelty claim** в §5.1 (per INSIGHT-15):
- Empirical industrial case-study применения ETGPO+Promptimizer+Vanderbilt catalog к production code-review агенту в Russian-corp среде
- AITL rationale-stream extension в prompt-only regime (free-text W1 Q16 → ETGPO guidance blocks)
- Empirical demonstration of cluster-and-patch pipeline на 6 jury-feedback events в коде ревью
- Honest documentation of feedback infrastructure design defects discovered through measurement (FeedbackEventParser bug, top-level capture)
