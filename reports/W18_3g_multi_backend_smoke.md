# W18 Task G.0 — Multi-backend Pre-flight Smoke

**Date:** 2026-05-12
**Goal:** Risk-down before committing 4-5h to the cross-model bench (`runs/crossmodel_*.jsonl`).
**Method:** Send a trivial `"Say hello in one short sentence."` prompt to each of the 8 candidate backends; capture status / latency / error. Then re-probe working endpoints with a juror-shaped JSON-mode prompt to validate `response_format=json_object` works.

Harness: [`scripts/smoke_backends.py`](../scripts/smoke_backends.py)
Raw results: [`reports/W18_3g_smoke_results.jsonl`](W18_3g_smoke_results.jsonl)

---

## Per-model status

| # | Model | Status | Latency (smoke) | Latency (JSON-mode probe) | Notes |
|---|---|---|---|---|---|
| 1 | GigaChat-2-Max | OK | 140 ms | 0.55 s | OAuth `GIGACHAT_API_CORP` scope works; `response_format=json_object` valid |
| 2 | GigaChat-2 (smaller; "Lite" not in catalog) | OK | 117 ms | 0.21 s | Same auth as Max |
| 3 | Claude Opus 4.7 | OK | 5.0 s | 11.9 s | `claude -p --model claude-opus-4-7` (Max subscription OAuth) |
| 4 | Claude Haiku 4.5 | OK | 19.2 s | 9.0 s | `claude -p --model claude-haiku-4-5`; wraps JSON in ```json fence — strip in parser |
| 5 | Codex / GPT-5.4 | OK | 3.9 s | 6.2 s | `codex exec --model gpt-5.4` (ChatGPT Plus subscription OAuth) |
| 6 | GLM-4.6 (Z.ai) | OK\* | 5.2 s | 23.4 s | Reasoning model — needs `max_tokens >= 256` to leave headroom after CoT |
| 7 | Qwen-3.5 | **FAIL** | — | — | No `DASHSCOPE_API_KEY` / `QWEN_API_KEY` / `OPENROUTER_API_KEY` anywhere |
| 8 | DeepSeek-V4 | **FAIL** | — | — | No `DEEPSEEK_API_KEY` in `.env` / `deploy/.env` / shell env |

\* GLM-4.6 returned empty content on initial smoke (`max_tokens=64`) because its hidden reasoning chain (~110 tokens for "say hello") exhausted the budget. Smoke harness was patched to default to `max_tokens=512`; re-probe succeeded. **Action for bench**: keep `max_tokens >= 4096` for GLM-4.6 jurors (existing `scripts/run_glm_juror_v3.py` already does this via streaming; no change needed).

---

## Token / credential availability

| Source | Tokens present |
|---|---|
| `/root/am-ai-rew/.env` | `BITBUCKET_ACCESS_TOKEN`, `GITLAB_ACCESS_TOKEN`, `ZAI_API_KEY` |
| `<deploy>/.env` (локально) | `GIGACHAT_API_KEY` (base64 `<clientId>:<secret>`), `ZAI_API_KEY` |
| `claude` CLI | `/root/.nvm/.../claude` v2.1.139 — OAuth via Max subscription, models `claude-opus-4-7`, `claude-haiku-4-5` work |
| `codex` CLI | `/root/.nvm/.../codex` v0.123.0 — OAuth via ChatGPT Plus, model `gpt-5.4` works |
| **Missing** | `DEEPSEEK_API_KEY`, `DASHSCOPE_API_KEY` / `QWEN_API_KEY` / `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` (not needed — CLI used), `OPENAI_API_KEY` (not needed — CLI used), `GEMINI_API_KEY` (not in scope) |

(Values redacted from this report. Files cited so reviewer can confirm presence without paste.)

---

## Endpoints validated

| Provider | URL | Auth |
|---|---|---|
| GigaChat OAuth | `<gigachat-oauth-endpoint>` (corporate) (scope `GIGACHAT_API_CORP`) | `Authorization: Basic <GIGACHAT_API_KEY>` + `RqUID: <uuid4>` |
| GigaChat chat | `<gigachat-chat-endpoint>` (corporate) | `Authorization: Bearer <token>` (15-min TTL) |
| Z.ai GLM | `https://api.z.ai/api/coding/paas/v4/chat/completions` (Coding Plan subscription) | `Authorization: Bearer $ZAI_API_KEY` |
| Claude CLI | local subprocess; no URL | OAuth |
| Codex CLI | local subprocess; no URL | OAuth |

Corporate-internal GigaChat host (default in rewAI Helm chart, name redacted) is **not reachable** from this environment — the alternative corporate endpoint works with the same credentials.

---

## Wiring delta for `harness/jury.py`

`PROVIDER_PRESETS` currently has: `claude`, `codex`, `gemini`, `groq`, `glm`, `deepseek`, `openai`. **No GigaChat preset** — needs a new `GigaChatJuror` class that does the OAuth → Bearer two-step before the chat call. Pattern is straightforward (see `smoke_gigachat()` in `scripts/smoke_backends.py`). Two extra fields needed in `JurorConfig`: `oauth_url`, `oauth_scope`. Token can be cached for ~14 min.

**Estimated wiring time:** ~30 min including a unit test.

---

## Recommended cut tier

**Tier 1.5 — 6 of 8 models** (omit Qwen and DeepSeek):

| # | Model | Provider | Cost per run |
|---|---|---|---|
| 1 | GigaChat-2-Max | the bank B2B (CORP scope) | metered, billed to the bank account |
| 2 | GigaChat-2 | the bank B2B | metered |
| 3 | Claude Opus 4.7 | Max subscription | $0 marginal |
| 4 | Claude Haiku 4.5 | Max subscription | $0 marginal |
| 5 | GPT-5.4 (Codex) | ChatGPT Plus | $0 marginal |
| 6 | GLM-4.6 | Z.ai Coding Plan | $0 marginal (flat subscription) |

This gives a **6-way cross-model comparison** that already covers two model families per "side":
- proprietary Russian (GigaChat-2-Max, GigaChat-2)
- proprietary US/EU (Claude Opus, Claude Haiku, GPT-5.4)
- proprietary Chinese (GLM-4.6)

The thesis claim "rewAI generalises across LLM families" is defensible with 6.

### Time budget for full bench (Tier 1.5)

Formula: `N_models × N_prompts × N_PRs × per-PR_latency`

| Component | Value |
|---|---|
| N_models | 6 |
| N_prompts | 2 (e.g., v1 vs v1.1 protocol) |
| N_PRs (selection.v3 expanded set) | 52 |
| Per-PR latency (juror over 80KB diff) | 3–5 min (GLM dominant; observed in v3 run) |
| **Wall-clock estimate** | 6 × 2 × 52 × 4 min = **41.6 h naive sequential** |
| **Parallel (model = thread, prompts sequential)** | ≈ 7 h |
| **Parallel (model + prompt = 12 threads)** | ≈ 3.5 h |

Run inside `nohup` with per-model JSONL append + resume logic (already proven in `scripts/run_glm_juror_v3.py`). Budget 4.5 h with 1-h slack — fits the 13-15 May window.

### Fallback: Tier 1 cut (4 models)

If wiring GigaChat into `jury.py` slips, fall back to the 4 models that already work with current `harness/jury.py`:

- Claude Opus 4.7 (`claude` preset)
- Claude Haiku 4.5 (same preset, different `--model`)
- GPT-5.4 (`codex` preset)
- GLM-4.6 (`glm` preset)

This loses the GigaChat side entirely → weakens the "the bank backbone vs others" comparison. Avoid if possible.

---

## Blockers requiring user attention

1. **Qwen-3.5** — no credentials anywhere. Options, in priority order:
   - (a) Provide an `OPENROUTER_API_KEY` (covers `qwen/qwen-2.5-72b-instruct` + many others); ~$5 prepaid sufficient for the bench
   - (b) Provide a `DASHSCOPE_API_KEY` (Alibaba direct, cheaper but Chinese billing)
   - (c) **Drop Qwen from the bench** — recommended given the time budget and that GigaChat covers the "non-US frontier" angle. (Note: rewAI's Java GigaChat agent has `cleanQwen3Content()` — suggesting GigaChat-2 may itself be Qwen3-based internally; including a separate Qwen would partially be a self-comparison.)

2. **DeepSeek-V4** — no `DEEPSEEK_API_KEY`. Options:
   - (a) Provide one; DeepSeek's pay-as-you-go is ~$0.27/M input tokens — full bench ≤ $5
   - (b) **Drop from bench** — recommended for the same time-budget reason; GLM-4.6 already covers Chinese-frontier representation

3. **Anthropic API rate limits via Max subscription**: `claude -p` over 52 PRs × 2 prompts × 2 Claude models = 208 calls. Max subscription cap is generous but not infinite. If we hit a 429, we have GLM-4.6 to substitute.

**My recommendation:** ship Tier 1.5 (6 models, no Qwen, no DeepSeek). If user later provides OpenRouter or DeepSeek keys, both can be added in <30 min — both are pure OpenAI-compatible HTTP calls, no new code paths.

---

## Findings summary

- 6/8 endpoints reachable and validated end-to-end with JSON-mode output.
- GigaChat needs a new juror class (~30 min work); all credentials are in `deploy/rewai/deploy/.env`.
- GLM-4.6 requires `max_tokens >= 256` (reasoning headroom) — existing v3 juror script already configured correctly.
- Qwen and DeepSeek are blocked on missing credentials, not on capability.
- Cross-model bench at 6 models × 2 prompts × 52 PRs is feasible in ~3.5 h with 12-way parallelism, or ~7 h with 6-way.

---

## Addendum 2026-05-12 — Qwen + DeepSeek активированы (Tier 1 confirmed)

User-provided credentials через `NEW_MODELS_API_KEY` в `.env`, endpoint `<on-prem-inference-endpoint>` (corporate on-prem inference, OpenAI-compatible, self-signed TLS, IP redacted).

| Model | Status | Smoke (Say hello) | Notes |
|---|---|---|---|
| DeepSeek-V4-Flash | ✅ | 10 completion tokens, clean content | Standard OpenAI-compatible |
| Qwen3.5-397B-A17B-FP8 | ✅ | 1 content + 314 reasoning tokens | Reasoning model — bench requires `max_tokens ≥ 2048` (same gotcha как GLM-4.6) |

**Cross-family bench финальный состав (Tier 1, 8 моделей):**

| Семейство | Модель | Production-deployable RU |
|---|---|---|
| the bank (GigaChat) | GigaChat-2-Max | ✅ |
| the bank (GigaChat) | GigaChat-2 | ✅ |
| Anthropic | Claude Opus 4.7 | ❌ (eval-only) |
| Anthropic | Claude Haiku 4.5 | ❌ (eval-only) |
| OpenAI | Codex GPT-5.4 | ❌ (eval-only) |
| Z.ai/Zhipu | GLM-4.6 | 🟡 (Coding Plan; self-host теоретически) |
| Alibaba | <corporate Qwen build> | ✅ (on-prem endpoint, redacted) |
| DeepSeek | DeepSeek-V4-Flash | ✅ (on-prem endpoint) |

**Winner-pool = 5 production-deployable моделей** {GigaChat-2-Max, GigaChat-2, Qwen3.5, DeepSeek-V4-Flash, GLM-4.6}. Это уже **полноценная Pareto-frontier comparison** для F0.5 cost/quality.

**Методологически важный момент про Qwen vs GigaChat:**

rewAI Java codebase содержит `cleanQwen3Content()` метод → GigaChat-2-Max **разделяет архитектурную базу с Qwen3-семейством** (либо derived из, либо trained на Qwen3 базе). С Qwen3.5 в bench это **превращается в полезный сигнал**, не в self-comparison:

- Δ(Qwen3.5 vs GigaChat-2-Max) изолирует **«the bank-specific training quality»** на близкой архитектуре
- Δ(DeepSeek-V4-Flash vs Qwen3.5) изолирует **«семейные различия (DeepSeek MoE vs Qwen MoE)»**
- Δ(GLM-4.6 vs Qwen3.5) — другой Chinese family, разная архитектура (GLM dense vs Qwen MoE)

В §4.3 это раскрывается как «cross-family decomposition»: 4 пары comparisons → 4 attributable contrasts.

**Time budget для full bench:**
- 8 моделей × 2 промпта × 52 PR × ~3-5 min/PR
- Sequential: ~55 hours (нерealistically long)
- Parallel по моделям (8 streams): ~7 hours
- Parallel по model × prompt (16 streams): ~3.5 hours

Hardware bottleneck: rate-limits на каждом endpoint'е. Стратегия:
- the bank: 2 параллельных stream (Max + Lite)
- Anthropic: 1 stream через `claude -p` (Opus + Haiku последовательно, чтоб не упереться в rate)
- OpenAI: 1 stream (Codex)
- Z.ai: 1 stream
- Inference endpoint (on-prem, redacted): 1 stream (Qwen + DeepSeek последовательно, чтоб не упереть on-prem GPU)

= 5 параллельных stream, ~7 hours wall-clock. Окно 13-15 мая позволяет.
