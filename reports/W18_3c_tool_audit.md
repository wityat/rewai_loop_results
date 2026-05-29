# W18-3c: Tool-call success rate audit (rewAI full pipeline)

**Источник:** логи pod'а `rewai-dryrun` за период вчерашнего полного прогона (2026-05-04 15:14-16:14 UTC = 18:14-19:14 MSK), 29 PR.

## Сводка fail-rate

| Tool | OK | Err | Total | **Fail%** |
|---|---:|---:|---:|---:|
| `prDescription` | 76 | 87 | 163 | 53.4% |
| `getFileContent` | 34 | **64** | **98** | **65.3%** |
| `getFileTree` | 1 | 4 | 5 | 80.0% |
| **TOTAL** | 111 | 155 | 266 | **58.3%** |

**58% всех tool вызовов в full pipeline возвращают ошибку.**

## По категориям ошибок

### `prDescription` (53.4% fail) — НЕ bug, datasets-эффект

```
78×  "Описание PR не найдено. Продолжай выполнение задачи без этой информации."
```

В golden dataset 78 PR'ок имеют пустое `description`. Это **легитимный** "fail" — модель спрашивает, rewAI говорит "пусто", модель продолжает без описания. Не вредно для pipeline.

### `getFileContent` (65.3% fail) — **БАГ в rewAI**

Главный паттерн — model emits filename **с whitespace/escape-артефактами**, а rewAI передаёт строку в JGit без санитизации:

```
"Ошибка при получении строк: File 'pkg/deploy/deployment_client/client.go\ }' not found in branch '...'"
"Ошибка при получении строк: File '.gitlab-ci.yml\ }' not found"
"Ошибка при получении строк: File '<service>/configs/env.py\\ }' not found"
"Ошибка при получении строк: File '.pre-commit-config.yaml\ ' not found"
```

Видно: имена файлов с `\ }`, `\n}`, `\ ` (пробел в конце). Это **остатки JSON-сериализации arguments** — `{"arg0": "client.go\n}"` или `{"arg0": "client.go "} ` — rewAI парсит arg0 буквально, без trim.

Симптом: pipeline тратит токены и round-trip'ы на инструмент, который **никогда не возвращает данные**, и модель не может извлечь cross-file context.

### `getFileTree` (80% fail)

Вызывается редко (5 раз). Из 4 ошибок — все с пустым ответом. На больших репах модель просит дерево, получает огромный текст (ai-pr-reviewer-recservice — 250 файлов), но не может найти конкретный путь и снова падает в `getFileContent` cycle.

## Что это объясняет

Возвращаемся к W17-2 результату: **full pipeline точечно НЕ лучше юрора**, и на маленьких/больших PR равно бесполезен в цепочке tools. Теперь причина известна:

1. **65% getFileContent fail** → модель не получает cross-file context, на котором tools должны были помочь.
2. **Token budget** тратится на бесполезные tool round-trips (rewAI хардкодит лимит 5 tool calls/session — но 5 fail'ов = 5 потраченных слотов).
3. **Sub-processors** (Detailed/Context/Validation) полагаются на собранный контекст; если он пустой/ошибочный, sub-processors не добавляют ценности.

То есть отрицательный точечный Δ full vs juror объясняется **багом в rewAI**, а не tools/RAG как концепцией. Если rewAI сделать `arg0.strip()` перед git-операцией — full pipeline может действительно подняться над juror.

## Влияние на v2 spec

| Решение | Pros | Cons |
|---|---|---|
| **Патч rewAI**: `Filename.normalize()` (`.trim()`, drop trailing `\\n`/`\\}`) перед `git show`/`git ls-files` | Дешёвый фикс, прямая атрибуция эффекта | Требует commit в rewAI prod-кода — координация с владельцами |
| **Промпт-инжиниринг tool descriptions**: обновить description `getFileContent` чтобы модель не вставляла `\\n` в args | Без code-change, можно через ConfigMap | Не гарантированно — модель всё равно может ошибаться |
| **v1 без tools** (current path) | Не зависит от rewAI bugs | Низкий recall на больших PR |

**Рекомендация для v2 spec:** комбо — **в v1 deploy остаётся prompt-only режим** (избегаем bug); в v2 spec **добавить filename-sanitization как отдельный exp** (1-day patch, перепрогнать full baseline, посмотреть на новый Δ). Это даст чистую атрибуцию: «full pipeline без bug дает +N pp на R или нет».

## Sample raw error patterns

Top 10 unique fail snippets из 64 `getFileContent` ошибок:

| n | tool | первые 80 символов |
|---:|---|---|
| 4 | getFileContent | File 'pkg/deploy/deployment_client/client.go\\ }' not found in branch '...' |
| 4 | getFileContent | File 'pkg/deploy/deployment_client/helpers_test.go\\ }' not found |
| 3 | getFileContent | File '<service>/configs/env.py\\ }' not found in branch '...' |
| 2 | getFileContent | File '.gitlab-ci.yml\\ }' not found |
| 2 | getFileContent | File '.pre-commit-config.yaml\\ ' not found |
| 2 | getFileContent | File '<service>/internal/kafka/kafka_cons...\\ }' not found |

## Артефакты

- `/tmp/dryrun-logs/full-baseline-run.log` — 262k строк kubelet log retention
- Raw line format: `GigachatRequest.Message(role=FUNCTION, content="<resp>", ..., name=<tool>)`
- Анализ: 266 FUNCTION-role responses из всех 29 PR
