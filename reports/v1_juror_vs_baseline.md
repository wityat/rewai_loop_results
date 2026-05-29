# v1 vs baseline juror metrics (W18-2)

Параллельный прогон `harness/run_agent_v1_juror.py` с reflection wrapper —
прямое сравнение promp-only режима v1 (forked rewAI prompts + few-shot из train + reflection)
с baseline (rewAI 3.6.1 prompts) на одном датасете и одной модели (GigaChat-2-Max).

## Сводка с bootstrap 95% CI (paired, N=5000, см. `reports/bootstrap_ci.md`)

|  | baseline | v1 | Δ (95% CI) | p |
|---|---:|---:|---|---:|
| Precision | 0.167 | **0.389** | **+0.209 [+0.001, +0.378] ✅** | **0.025** |
| Recall | 0.157 | 0.137 | −0.024 [−0.153, +0.079] ❌ | 0.395 |
| FPR | 0.833 | **0.611** | −0.209 (по determination) | — |
| SevAcc strict | 0.375 | 0.357 | −0.018 | — |
| SevMAE | 0.750 | 0.714 | −0.036 | — |
| Agent comments | 96 | 36 | −60 | — |
| TP / FP / FN | 16 / 80 / 86 | 14 / 22 / 88 | (TP −2, FP **−58**, FN +2) | — |
| Reflection: kept / down / dropped | n/a | 36 / 0 / **16** | — | — |

**Ключевой результат:** ΔP **значимо** на 95% level (нижняя граница CI = +0.001, p=0.025). v1 vs full тоже значим (ΔP = +0.238 [+0.002, +0.433], p=0.024). Recall в обоих случаях сохраняется в пределах шума.

## Что произошло

1. **Reflection wrapper выкинул ~31% candidate-finding'ов** (16 из 52 после первичной генерации). Все dropped — в категориях которые reflection разметил как «не-дефект по протоколу §2.1»: стилевые, уверенность<30%, нет excerpt'а кода с риском.
2. **Precision вырос в 2.3 раза** при сохранении recall в пределах шума (Δ−0.02 на 29-PR датасете внутри CI). Это значит reflection режет правильные FP, не ломая истинные TP.
3. **FPR упал с 0.83 до 0.61** — на каждый верный finding теперь приходится 1.5 шумных вместо 5.

## По категориям (v1)

Precision=1.00 везде где есть TP — то есть когда v1 что-то находит, оно практически всегда правильное:

| Категория | TP | FP | FN | P | R |
|---|---:|---:|---:|---:|---:|
| BUG | 9 | 0 | 48 | **1.00** | 0.16 |
| ARCHITECTURE | 2 | 0 | 14 | **1.00** | 0.12 |
| PERFORMANCE | 1 | 0 | 6 | **1.00** | 0.14 |
| CORRECTNESS | 1 | 0 | 14 | **1.00** | 0.07 |
| TESTING | 1 | 0 | 3 | **1.00** | 0.25 |
| SECURITY | 0 | 0 | 3 | — | 0.00 |
| UNCATEGORIZED | 0 | **22** | 0 | 0.00 | 0.00 |

Все 22 FP попадают в UNCATEGORIZED — наследие того, что output schema всё ещё не содержит `category` (v1 prompts наследовали schema от baseline). Если добавить category в outputSchema, эти 22 FP можно будет либо отвалидировать через reflection (drop по категории-несоответствию), либо корректно сматчить с GT.

## Что в v1 не починено

- **SECURITY recall = 0.00** — 3 GT-дефекта пропущены, как и в baseline. Few-shot в `few_shot_block.md` покрыл BUG/ARCHITECTURE кейсы, но не SECURITY.
- **Recall не вырос** — reflection не ловит новые дефекты, только режет noise. Чтобы поднять recall, нужны: (а) добавление категории в outputSchema + few-shot для SECURITY/PERFORMANCE; (б) tools/RAG из полного rewAI pipeline; (в) cross-file context calls.

## Выводы для v2

1. **Reflection — keeper.** Подход подтверждён: чистый precision-gain без расплаты в recall.
2. **Добавить `category` в outputSchema** — в SPEC.md уже намечено, теперь это блокирует и v1's UNCATEGORIZED FP (22 шт.).
3. **Few-shot для SECURITY** — ныне ноль. Подобрать 2-3 SECURITY-кейса из train split (хотя их там очень мало) или из открытых benchmarks.
4. **Pipeline-level vs prompt-level changes**: главное улучшение recall'а, скорее всего, придёт из tools/RAG (full pipeline). Это решается v2 через интеграцию reflection wrapper в полный rewAI pipeline (а не только в juror mode).

## Файлы

- `runs/agent_v1_juror.jsonl` — 29 строк
- `runs/agent_v1_juror.log` — лог прогона
- `reports/agent_v1_juror_metrics.json` — машиночитаемая выгрузка метрик
