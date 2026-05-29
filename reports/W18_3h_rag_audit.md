# W18-3h: RAG audit

**TL;DR.** RAG в текущей prod-конфигурации rewAI 3.6.1 фактически не активен на наших MR. Это threats-to-validity для интерпретации full-vs-juror gap'а: разница не объясняется RAG-вкладом.

## Архитектура RAG в rewAI 3.6.1

Два слоя VectorStore:

1. **Глобальный pgvector** (Spring AI `pgvector` autoconfig, schema=`ucp`, table=`vector_store_extended`, embedding dim 1024 для GigaChat-Embeddings) — autowired в `RagTools` бин (helm/rewai/values.yaml:120, helm/rewai/templates/postgres.yaml:15–23).

2. **Per-PR `SimpleVectorStore`** в `ReviewProcessor.process()` (строки 113–130):
   - Условие создания: `ragConfig.isEnabled() && !reviewerConfig.getUserRag().isEmpty()` (строка 116)
   - Если условие истинно: создаётся `new SimpleChunkingVectorStore(SimpleVectorStore.builder(...), ...)` (строки 117–118), наполняется из `reviewerConfig.getUserRag()` (строки 121–127)
   - Если условие ложно: `vectorStore = null` (строка 129)
   - Передаётся в subprocessors; каждый subprocessor создаёт `new RagTools(vectorStore)` с этим LOCAL store — глобальный pgvector **не используется** в review-pipeline

Subprocessors создают `new RagTools(vectorStore)` (not autowired):
- `DetailedReviewSubProcessor.java:116` — `vectorStore != null ? new Object[]{..., new RagTools(vectorStore)} : ...`
- `ReviewFirstViewSubProcessor.java:67` — аналогично
- `CustomerInstructionSubProcessor.java:82` — аналогично

## Параметры поиска (hardcoded)

В `RagTools.ragSearch()` (`tools/RagTools.java`):
- `similarityThreshold=0.68` — строка 65
- `topK=1` — строка 66 (несмотря на docstring «default 3, range 1-10» строки 37–38 и 47–48)
- При `vectorStore == null` метод возвращает `"RAG отсутствует, не выполняй поиск. Продолжай выполнение задачи без RAG"` — строка 55

В `SimilarityChecker` (`subprocessors/similarity/SimilarityChecker.java`):
- `SIMILAR_THRESHOLD=0.9` — строка 11
- `COUNT_OF_DOCS=1` — строка 12

## Промпты

Все 4 промпта в `prompts/review/`:
- `ReviewDetailedPrompt.md`
- `ReviewFirstViewPrompt.md`
- `ReviewDescriptionPrompt.md`
- `ReviewUserInstructionsPrompt.md`

— **не упоминают** RAG / ragSearch / документацию (grep по rag|vector|ragsearch дал 0 совпадений в каждом). Модель имеет инструмент `ragSearch` через `@Tool` annotation, но **не инструктирована его использовать**. Таким образом, активация RAG зависит от self-initiative модели.

## Эмпирический сигнал

В наших prod-прогонах по 4 файлам (`rewai_baseline_juror.jsonl`, `rewai_baseline_full_v6.jsonl`, `agent_v1_juror.jsonl`, `agent_v1.1_juror.jsonl`): **229 финальных findings, 0 упоминаний слова «rag» или ragSearch** в тексте finding'ов.

## Конфигурация на пилотных репо

`application.yml:6`: `rag.enabled: ${RAG_ENABLED:true}` — флаг включён по умолчанию. Однако второе условие (`!reviewerConfig.getUserRag().isEmpty()`) не выполнено: на пилотных репо, используемых для измерений, `user_rag` в `reviewer-config.yml` не задан. Следовательно:
- `vectorStore = null`
- `RagTools.ragSearch()` возвращает «RAG отсутствует» без поиска
- Инструмент технически присутствует в tool list subprocessors, но бесполезен

README (`README.md:273–277`) явно описывает RAG как **опциональную** фичу, активную только при наличии `user_rag` в конфиге.

## Чего нет в audit'е (defer)

- `SELECT COUNT(*) FROM ucp.vector_store_extended` — требует DB access; выводы те же, поскольку review-pipeline в любом случае использует per-PR store, не глобальный pgvector
- Trace одного полного prompt-call с tool list — требует enable debug logging в проде; зафиксировано в Future Work для главы 5

## Следствия для ВКР

1. **Глава 4 §4.4 «Tool usage analysis»**: RAG inactive — подтверждается. Инструмент присутствует в tool list, но `vectorStore=null` → немедленный early-return. Tools/RAG redesign — Future Work для v2.
2. **TtV §RAG**: добавить «full-pipeline баланс metrics vs juror НЕ зависит от RAG-stack'а в нашей конфигурации, поскольку RAG в prod-pipeline не запрашивается (`user_rag` не сконфигурирован); разница full vs juror объясняется sub-processor дедупликацией / similarity check (`SIMILAR_THRESHOLD=0.9`), не RAG».
3. **Глава 5 future work**: «Activation of RAG via prompt instruction + per-repo `user_rag` content (architecture docs, API contracts) — высокоприоритетный candidate для v2 итерации».

## Артефакты

- `/tmp/rewai-repo/ai-pr-reviewer-service/src/main/java/ru/sbrf/ucpcloud/tools/RagTools.java` (строки 37–66: параметры, null-guard)
- `service/agents/review/ReviewProcessor.java:113–130` (per-PR vectorStore creation)
- `subprocessors/DetailedReviewSubProcessor.java:116`, `ReviewFirstViewSubProcessor.java:67`, `CustomerInstructionSubProcessor.java:82` (`new RagTools(vectorStore)`)
- `subprocessors/similarity/SimilarityChecker.java:11–12` (SIMILAR_THRESHOLD, COUNT_OF_DOCS)
- `resources/application.yml:6` (RAG_ENABLED default)
- Прогоны (0 RAG mentions): `runs/{rewai_baseline_juror,rewai_baseline_full_v6,agent_v1_juror,agent_v1.1_juror}.jsonl` — 229 findings total
- Helm config: `helm/rewai/templates/postgres.yaml:15–23` (pgvector table), `helm/rewai/values.yaml:120` (vectorTable)
