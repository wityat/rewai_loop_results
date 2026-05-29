# Track G — Codex GPT-5 v1 blocker

**Дата:** 2026-05-13
**Контекст:** Track G cross-model bench (8 backends × 2 prompts = 14 cells).

## Задача
Прогнать `crossmodel-codex-gpt-5-v1`: backend Codex CLI (GPT-5) на golden_dataset v5
(52 PR) с промптом v1, потом llm-judge → metrics JSON.

## Что случилось
Codex CLI упёрся в usage limit подписки ChatGPT Plus.
Из `logs/crossmodel_stream_C.out`, начиная с PR 28/52, каждый вызов падает с:

```
ERROR: You've hit your usage limit. Upgrade to Pro
(https://chatgpt.com/explore/pro), ... try again at 11:55 PM.
```

Это персистентная ошибка billing cycle — retry в рамках текущего цикла даст
тот же результат. Поэтому Codex v1 run так и не был запущен (нет
`runs/crossmodel_codex-gpt-5_v1.jsonl`).

## Состояние cells Codex
- **codex-gpt-5_original**: частичное покрытие.
  - `runs/crossmodel_codex-gpt-5_original.jsonl`: 27 PR ok.
  - `runs/crossmodel_codex-gpt-5_original.jsonl.errors`: 25 PR (usage limit, начиная с 28/52).
  - `reports/llm_judge_crossmodel_codex-gpt-5_original_metrics.json`: посчитан,
    но `n_agent_comments=59`, TP=21, P=0.356, R=0.107 — на subset 27 PR.
  - `n_prs=52` в JSON — это размер GT, не coverage. Реальное покрытие 27/52 (≈52%).
- **codex-gpt-5_v1**: данных нет вообще.

## Impact на анализ §4.3
Из 14 целевых cells (7 моделей × 2 prompts) у нас 13 с llm-judge metrics:
все cells кроме `codex-gpt-5_v1`.

Для cross-model сравнения в §4.3 декларировать:
> "Codex GPT-5: partial coverage — original prompt считается на 27/52 PR
> из-за usage-limit подписки ChatGPT Plus; v1 prompt отсутствует."

Не делать sole-conclusion из Codex P/R чисел: subset 27 PR ≠ полный bench,
не сравним 1:1 с остальными моделями на 50–52 PR.

## Решение
**НЕ retry Codex.** Usage limit персистентен до сброса billing cycle подписки
(точная дата неизвестна, но как минимум сутки). До защиты 9 июня времени
ещё есть, но critical path — golden dataset / анализ существующих 13 cells,
а не chase Codex.

## Sidenote: glm-4-6_original тоже частично
`runs/crossmodel_glm-4-6_original.jsonl`: 51 unique PR (не 52),
`runs/crossmodel_glm-4-6_original.jsonl.errors`: 1 PR.
`reports/llm_judge_crossmodel_glm-4-6_original_metrics.json` посчитан на 51/52
(`n_prs=52` в JSON — это GT size; coverage 51/52 ≈ 98%, можно использовать как
полноценный cell с оговоркой в footnote).
