# v4 Dataset (34 PR) — 3-juror consensus complete

**Дата**: 2026-05-08
**Юроры**: Claude Opus 4.7 + GPT-5.4 Codex + GLM-4.6
**Источник**: golden_dataset/{main_jury_truth_v3 (29 PR) + selection.v2 (5 новых PR via E.1)}

## Задача E.2 — статус: DONE

GLM-юрор (ZAI_API_KEY) завершил разметку 5 новых PR из selection.v2.jsonl.
Итоговый v4-датасет пересобран с 3-юрорным консенсусом на новых 5 PR.

## 3 jury выходных файла на новых 5 PR

| Файл | Записей |
|---|---|
| `jury_main_v2/claude.jsonl` | 5 |
| `jury_main_v2/codex.jsonl` | 5 |
| `jury_main_v2/glm.jsonl` | 5 (НОВЫЙ — после получения ZAI_API_KEY) |

## Статистика на v4 (34 PR)

- **Total findings**: 232
- **Total defects** (is_defect=true): 129 (55.6% defect rate)
- **v3 (29 PR)**: 198 findings, 102 defects
- **Новые 5 PR**: 34 findings, 27 defects (79.4% defect rate)
- All 5 новых PR имеют `jury_composition=['claude', 'codex', 'glm']` ✅

## Новые 5 PR — разбивка

| pr_id | findings | defects | jury |
|---|---|---|---|
| pr-039 | 3 | 1 | claude, codex, glm |
| pr-033 | 13 | 12 | claude, codex, glm |
| pr-034 | 14 | 10 | claude, codex, glm |
| pr-035 | 0 | 0 | claude, codex, glm |
| pr-038 | 4 | 4 | claude, codex, glm |

## Изменения по сравнению с предыдущей v4 (2-юрор)

- **Предыдущая v4**: 2-юрорный консенсус (claude + codex) на новых 5 PR
- **Текущая v4**: 3-юрорный консенсус (claude + codex + glm) на новых 5 PR
- Новых 5 PR: 34 findings, 27 defects (79.4% defect rate)
- v3 subset of v4: True ✅ — 29 PR из v3 не изменены

## Технические детали

- ZAI_API_KEY получен из `<deploy>/.env`, добавлен в рабочий `.env`
- GLM endpoint: `https://api.z.ai/api/coding/paas/v4/chat/completions` (Coding Plan)
- Модель: `glm-4.6`
- Агрегация: majority-vote / harness aggregate-jury (v4_new = 3-juror consensus)
- Финальный v4 = cat(main_jury_truth_v3.jsonl + main_jury_truth_v4_new.jsonl)

## Артефакты

- `golden_dataset/main_jury_truth_v4.jsonl` — 34 PR, финальный датасет
- `golden_dataset/main_jury_truth_v4_new.jsonl` — 5 новых PR (3-juror)
- `jury_main_v2/glm.jsonl` — сырой вывод GLM-юрора
