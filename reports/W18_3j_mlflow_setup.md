# W18-3j: MLflow tracking setup + retro-log baselines

**Контекст.** Практ-отчёт §3.4 декларирует PromptOps-инфраструктуру через MLflow.
Phase 1 поднимает её как минимальный трекинг-сервер на sqlite, чтобы все
последующие прогоны (cross-model bench, v2, A/B-волны) ложились единообразно.

## Конфигурация

- **Tracking URI:** `sqlite:///mlflow.db` (по дефолту в `harness/mlflow_log_run.py`,
  переопределяется через `MLFLOW_TRACKING_URI`).
- **Артефакты:** `./mlruns/<exp_id>/<run_id>/artifacts/`.
- **Дефолтный эксперимент:** `rewai-thesis-baselines`.
- **UI:** `mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5000`.

## CLI

```bash
python -m harness.mlflow_log_run \
  --run runs/<agent>.jsonl \
  --metrics reports/<agent>_metrics.json \
  --agent-id <agent-id> \
  --dataset-id main_v3 \
  --log-file runs/<agent>.log \
  --run-name "human label" \
  --tag wave=W17 --tag matcher=line+sim \
  --param model=GigaChat-2-Max
```

Скрипт читает `reports/<agent>_metrics.json`, складывает скаляры (precision,
recall, fpr, severity_*, latency_p50/p95) и `by_category.*` метрики, заливает
JSONL+метрики+лог как артефакты.

## Что залогировано в Phase 1 retro-log

| run_name | matcher | precision | recall | агент |
|---|---|---:|---:|---|
| juror baseline (W17) | line+sim | 0.167 | 0.157 | rewai-baseline-juror |
| full pipeline v6 (W17 fixed) | line+sim | 0.135 | 0.098 | rewai-baseline-full-v6 |
| agent v1 (forked + reflection + ROC) | line+sim | 0.389 | 0.137 | agent-v1-juror |
| juror baseline (LLM-judge) | llm-judge | (см. reports) | | rewai-baseline-juror |
| full v6 (LLM-judge) | llm-judge | | | rewai-baseline-full-v6 |
| agent v1 (LLM-judge) | llm-judge | | | agent-v1-juror |

После запуска v1.1 прогона добавляется седьмая запись (`agent-v1.1-juror`,
`spec=v1.1`, `threshold=0.75`).

## Тэги — конвенция

- `wave` — `W17` / `W18` / `W19` / ...
- `matcher` — `line+sim` / `llm-judge`
- `spec` — `v1` / `v1.1` / `v2`...
- `pipeline` — `juror` / `full`
- `git_branch` — для cross-check'а версии кода

## Что планируется логировать в Phase 2-3

1. Cross-model bench: `agent_id=rewai-baseline-juror`, разные `param.model` и
   `param.endpoint`.
2. Wave A/B (W17→W18 переключение): доп `tag.deployed_version` и `tag.timewindow`.
3. Per-prompt версии: `param.prompts_sha` (SHA от `harness/rewai_prompts/`).

## Известные ограничения

- Sqlite-бэкенд — single-writer; для параллельного логирования из разных
  процессов придётся переехать на postgres-tracking. Для VKR sequential-логирование
  достаточно.
- Артефакты JSONL могут весить мегабайты — для долгосрочного хранения нужна
  S3-blobstore (вне scope VKR).
