"""LLM-jury runner: Claude / Gemini / Groq / GLM jurors.

Each juror receives the same system prompt (labeling_protocol.md) and the same
per-PR user message (metadata + diff + historical comments). Each returns
a `JurorOutput` JSON matching protocol §5.

Cost-optimized stack (all free):
  - Claude Opus 4.7 via `claude -p` subprocess (uses Max subscription OAuth)
  - Gemini 2.5 Pro via Google AI Studio HTTP (free tier)
  - GLM-4.5 via Z.ai HTTP (free tier; OpenAI-compatible)
  - Llama 3.3 70B via Groq HTTP (free tier; OpenAI-compatible)
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import requests

from harness.fetcher import load_env_tokens
from harness.schemas import (
    Candidate,
    JurorOutput,
    ReviewComment,
)
from harness.tagging import filter_human_comments


# ---------- prompt building ----------


_USER_PROMPT_TEMPLATE = """Analyze the following merge/pull request and return a `JurorOutput` JSON
matching section 5 of the labeling protocol.

**Rules to follow strictly:**
- Use the JSON schema exactly (no extra fields).
- severity ∈ {{CRITICAL, MAJOR, MINOR, INFO}}.
- category ∈ {{BUG, SECURITY, PERFORMANCE, ARCHITECTURE, CORRECTNESS, TESTING, STYLE}}.
- is_defect = false only for STYLE entries.
- source = "historical_review" iff the finding re-classifies an original human comment
  (include `historical_comment_id`); otherwise "juror" for your new findings.
- If uncertain, downgrade severity rather than upgrade; skip rather than invent.
- Every finding MUST have a specific file and line_start/line_end.

**IMPORTANT — diff vs comment timing:**
The "Diff" section below is the **final merged state** of the PR. Historical reviewer
comments may reference EARLIER code that was subsequently fixed before merge.
For each historical comment we provide a "buggy snippet at comment time" — the file
content as it was when the comment was written (±20 lines around the commented line).
When evaluating a historical comment:
- Compare the BUGGY SNIPPET (what the reviewer saw) against the FINAL DIFF (current state).
- If the snippet shows a real defect AND the final diff shows the fix → `is_defect=True, verdict=accepted`.
- If the snippet shows a real defect AND the final diff still has it → `is_defect=True, verdict=accepted`.
- If the snippet shows no real defect (style-only or non-issue) → `verdict=rejected`.
- If the snippet supports the comment but you'd reclassify severity/category → `verdict=reclassified`.
- DO NOT assume "current code looks fine, so the original comment was wrong" — the fix may have happened.

**PR metadata**
- pr_id: {pr_id}
- provider: {provider}
- project/repo: {project}/{repository}
- number: {number}
- title: {title}
- author: {author}
- state: {state}
- description:
{description}

**Changed files ({n_files})**
{files_summary}

**Diff (truncated to {diff_limit} chars total if large)**
```diff
{diff_text}
```

**Historical human review comments ({n_comments} after bot filter)**
{comments_text}

Respond with ONE JSON object matching the JurorOutput schema. No commentary outside JSON."""


def build_system_prompt(protocol_text: str) -> str:
    """Return the labeling protocol as-is — it already addresses the LLM audience."""
    return protocol_text


def _format_files_summary(candidate: Candidate, limit: int = 40) -> str:
    lines: list[str] = []
    for f in candidate.files[:limit]:
        lines.append(
            f"  - {f.path}  (+{f.added_lines}/-{f.removed_lines}, {f.status or 'modified'}"
            + (", binary" if f.is_binary else "") + ")"
        )
    if len(candidate.files) > limit:
        lines.append(f"  … and {len(candidate.files) - limit} more files")
    return "\n".join(lines) or "  (no file metadata)"


def _format_comments(comments: list[ReviewComment], limit: int = 40) -> str:
    human = filter_human_comments(comments)[:limit]
    if not human:
        return "  (no human review comments)"
    parts: list[str] = []
    for c in human:
        anchor = f"{c.file}:{c.line_start}" if c.file else "general"
        parts.append(
            f"\n[id={c.comment_id}] @{c.author} [{anchor}]"
        )
        parts.append(f"comment: {c.text.strip()[:1000]}")
        if c.commented_context:
            ctx = c.commented_context
            # cap snippet to keep prompt within budget
            if len(ctx) > 2000:
                ctx = ctx[:2000] + "\n…(snippet truncated)"
            parts.append(
                f"buggy snippet at comment time (commit {c.commented_commit[:8] if c.commented_commit else '?'}):\n"
                f"```\n{ctx}\n```"
            )
        else:
            parts.append("buggy snippet at comment time: (not available — see final diff above)")
    return "\n".join(parts)


def _join_diff_text(candidate: Candidate, diff_by_file: dict[str, str], limit: int) -> str:
    """Concatenate per-file diffs up to a total character budget.

    Prioritize files that are anchored by historical review comments — those
    are the ones jurors most need to see. Remaining budget goes to other files.
    """
    if not diff_by_file:
        return "(no diff text available)"

    anchored_files = {
        c.file for c in filter_human_comments(candidate.review_comments) if c.file
    }
    # Stable ordering: anchored first (by file order as stored), then the rest.
    file_order = sorted(
        candidate.files,
        key=lambda f: (0 if f.path in anchored_files else 1,),
    )

    parts: list[str] = []
    total = 0
    for f in file_order:
        chunk = diff_by_file.get(f.path, "")
        if not chunk:
            continue
        header = f"\n--- {f.path} (+{f.added_lines}/-{f.removed_lines})\n"
        if total + len(header) + len(chunk) > limit:
            remaining = max(0, limit - total - len(header))
            if remaining > 200:  # only include the tail if there's enough space to be useful
                parts.append(header + chunk[:remaining] + "\n…(truncated)")
            else:
                parts.append(f"\n--- {f.path} (skipped, budget exhausted)\n")
            # continue to note remaining files briefly
            skipped = [fx.path for fx in file_order[file_order.index(f) + 1:] if diff_by_file.get(fx.path)]
            if skipped:
                parts.append(f"\n…{len(skipped)} more file(s) with diffs not shown: " + ", ".join(skipped[:10]))
            break
        parts.append(header + chunk)
        total += len(header) + len(chunk)
    return "".join(parts) or "(no diff text available)"


def build_user_prompt(
    candidate: Candidate,
    diff_by_file: Optional[dict[str, str]] = None,
    diff_limit: int = 80000,
) -> str:
    m = candidate.metadata
    return _USER_PROMPT_TEMPLATE.format(
        pr_id=m.pr_id,
        provider=m.provider,
        project=m.project,
        repository=m.repository,
        number=m.number,
        title=m.title,
        author=m.author,
        state=m.state,
        description=(m.description or "(none)")[:2000],
        n_files=len(candidate.files),
        files_summary=_format_files_summary(candidate),
        diff_limit=diff_limit,
        diff_text=_join_diff_text(candidate, diff_by_file or {}, diff_limit),
        n_comments=candidate.tags.num_human_comments,
        comments_text=_format_comments(candidate.review_comments),
    )


# ---------- Juror base ----------


class JurorError(RuntimeError):
    pass


@dataclass
class JurorConfig:
    juror_id: str
    model: str
    api_key: Optional[str] = None
    endpoint: Optional[str] = None
    timeout_s: int = 300
    max_retries: int = 3
    retry_delay_s: float = 2.0
    extra: dict = field(default_factory=dict)


class Juror(ABC):
    """Common protocol: take a prepared prompt pair, return a validated JurorOutput."""

    def __init__(self, cfg: JurorConfig):
        self.cfg = cfg

    @property
    def juror_id(self) -> str:
        return self.cfg.juror_id

    @abstractmethod
    def _call(self, system_prompt: str, user_prompt: str) -> str:
        """Return raw text that should contain a JSON object matching JurorOutput."""

    def label(
        self,
        candidate: Candidate,
        system_prompt: str,
        user_prompt: str,
        protocol_version: str,
    ) -> JurorOutput:
        raw = self._call(system_prompt, user_prompt)
        parsed = _extract_json(raw)
        # Force consistent metadata regardless of what the model returned.
        parsed["pr_id"] = candidate.metadata.pr_id
        parsed["juror_id"] = self.juror_id
        parsed["protocol_version"] = protocol_version
        parsed.setdefault("timestamp", _now_iso())
        # Backfill fields the model may have omitted (or returned as null/empty string).
        # Normalize "" to None for nullable enum fields so pydantic accepts them.
        for i, f in enumerate(parsed.get("findings", []) or []):
            if not f.get("finding_id"):
                f["finding_id"] = f"{self.juror_id}-{candidate.metadata.number}-{i:03d}"
            if not f.get("source"):
                f["source"] = "juror"
            if f.get("confidence") is None:
                f["confidence"] = 0.7
            # Empty-string → None for optional fields with enum types.
            for k in ("verdict", "historical_comment_id", "original_severity"):
                if f.get(k) == "":
                    f[k] = None
            # Some models (GLM) return historical_comment_id as int; coerce to str.
            hcid = f.get("historical_comment_id")
            if hcid is not None and not isinstance(hcid, str):
                f["historical_comment_id"] = str(hcid)
            # Coerce stringified numbers in line_start/line_end (GLM occasionally
            # emits e.g. "238\"" or "42" instead of an int).
            for k in ("line_start", "line_end"):
                v = f.get(k)
                if isinstance(v, str):
                    digits = "".join(ch for ch in v if ch.isdigit())
                    if digits:
                        f[k] = int(digits)
                    else:
                        f[k] = 0
        return JurorOutput.model_validate(parsed)


def _extract_json(raw: str) -> dict:
    """Pull the first top-level JSON object out of a model response (tolerates fences)."""
    if not raw:
        raise JurorError("empty response")
    text = raw.strip()
    # Strip common markdown fences.
    if text.startswith("```"):
        # Find first newline after fence header, and the last fence.
        first_newline = text.find("\n")
        last_fence = text.rfind("```")
        if first_newline != -1 and last_fence > first_newline:
            text = text[first_newline + 1 : last_fence].strip()
    # Find the first { and matching }.
    start = text.find("{")
    if start < 0:
        raise JurorError(f"no JSON object found in response: {raw[:200]!r}")
    depth = 0
    end = -1
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        raise JurorError(f"unterminated JSON object: {text[start:start+400]!r}")
    try:
        return json.loads(text[start:end])
    except json.JSONDecodeError as e:
        raise JurorError(f"invalid JSON: {e}; text={text[start:end][:400]!r}")


def _now_iso() -> str:
    return datetime.datetime.utcnow().isoformat() + "Z"


# ---------- Claude juror (subprocess) ----------


# Explicit JSON Schema for JurorOutput.findings. Compatible with OpenAI strict
# structured output (additionalProperties=false everywhere, ALL fields in required,
# nullable via union types not enums-with-null) and Gemini responseSchema.
JUROR_OUTPUT_JSON_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "finding_id": {"type": ["string", "null"]},
                    "file": {"type": "string"},
                    "line_start": {"type": "integer"},
                    "line_end": {"type": "integer"},
                    "category": {
                        "type": "string",
                        "enum": [
                            "BUG", "SECURITY", "PERFORMANCE", "ARCHITECTURE",
                            "CORRECTNESS", "TESTING", "STYLE",
                        ],
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["CRITICAL", "MAJOR", "MINOR", "INFO"],
                    },
                    "is_defect": {"type": "boolean"},
                    "source": {"type": ["string", "null"]},
                    "historical_comment_id": {"type": ["string", "null"]},
                    "original_severity": {"type": ["string", "null"]},
                    "verdict": {"type": ["string", "null"]},
                    "reason": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                },
                "required": [
                    "finding_id", "file", "line_start", "line_end",
                    "category", "severity", "is_defect", "source",
                    "historical_comment_id", "original_severity", "verdict",
                    "reason", "confidence",
                ],
            },
        },
    },
    "required": ["findings"],
}


class ClaudeJuror(Juror):
    """Uses the local `claude` CLI in --print mode → Max-subscription OAuth → $0."""

    def __init__(self, cfg: JurorConfig, claude_bin: str = "claude"):
        super().__init__(cfg)
        self.claude_bin = claude_bin

    def _call(self, system_prompt: str, user_prompt: str) -> str:
        # Write system prompt to a temp file — --append-system-prompt-file.
        # Pipe user prompt via stdin to avoid Linux ARG_MAX (~128KB) on big prompts.
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as tf:
            tf.write(system_prompt)
            sp_path = tf.name
        try:
            args = [
                self.claude_bin,
                "-p",
                "--model",
                self.cfg.model,
                "--append-system-prompt-file",
                sp_path,
                "--output-format",
                "text",
                # Omit prompt argv → claude reads from stdin in --print mode.
            ]
            last_err: Optional[Exception] = None
            for attempt in range(self.cfg.max_retries):
                try:
                    result = subprocess.run(
                        args,
                        capture_output=True,
                        text=True,
                        timeout=self.cfg.timeout_s,
                        check=False,
                        input=user_prompt,
                    )
                    if result.returncode != 0:
                        raise JurorError(
                            f"claude CLI exit={result.returncode}: {result.stderr[:500]}"
                        )
                    return result.stdout
                except subprocess.TimeoutExpired as exc:
                    last_err = exc
                    time.sleep(self.cfg.retry_delay_s * (attempt + 1))
                except JurorError as exc:
                    last_err = exc
                    time.sleep(self.cfg.retry_delay_s * (attempt + 1))
            raise JurorError(f"claude CLI failed after retries: {last_err}")
        finally:
            try:
                os.unlink(sp_path)
            except OSError:
                pass


class CodexJuror(Juror):
    """Uses the local `codex exec` CLI → ChatGPT Plus/Pro subscription OAuth → $0.

    Requires the user to have run `codex login` once (OAuth via browser).
    """

    def __init__(self, cfg: JurorConfig, codex_bin: str = "codex"):
        super().__init__(cfg)
        self.codex_bin = codex_bin

    def _call(self, system_prompt: str, user_prompt: str) -> str:
        import tempfile

        # Codex `exec` takes one "instructions" blob — fold system + user together.
        combined = (
            "# SYSTEM INSTRUCTIONS\n\n"
            + system_prompt
            + "\n\n# USER TASK\n\n"
            + user_prompt
            + "\n\nRespond with ONE JSON object matching the schema. No other text.\n"
        )

        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False
        ) as schema_f, tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False
        ) as out_f:
            schema_f.write(json.dumps(JUROR_OUTPUT_JSON_SCHEMA))
            schema_path = schema_f.name
            out_path = out_f.name

        # Pass prompt via stdin (argv "-") to avoid Linux ARG_MAX (≈128KB) on big diffs.
        args = [
            self.codex_bin,
            "exec",
            "--model",
            self.cfg.model,
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--sandbox",
            "read-only",
            "--dangerously-bypass-approvals-and-sandbox",
            "--output-last-message",
            out_path,
            "--output-schema",
            schema_path,
            "--color",
            "never",
            "-",  # read prompt from stdin
        ]
        try:
            last_err: Optional[Exception] = None
            for attempt in range(self.cfg.max_retries):
                try:
                    result = subprocess.run(
                        args,
                        capture_output=True,
                        text=True,
                        timeout=self.cfg.timeout_s,
                        check=False,
                        input=combined,
                    )
                    if result.returncode != 0:
                        # Codex may print the prompt echo + banner to stdout before erroring.
                        err_detail = (result.stderr or result.stdout or "")[-500:]
                        raise JurorError(
                            f"codex CLI exit={result.returncode}: {err_detail}"
                        )
                    # Codex writes the final assistant message to --output-last-message.
                    try:
                        return Path(out_path).read_text() or result.stdout
                    except OSError:
                        return result.stdout
                except subprocess.TimeoutExpired as exc:
                    last_err = exc
                    time.sleep(self.cfg.retry_delay_s * (attempt + 1))
                except JurorError as exc:
                    last_err = exc
                    time.sleep(self.cfg.retry_delay_s * (attempt + 1))
            raise JurorError(f"codex CLI failed after retries: {last_err}")
        finally:
            for p in (schema_path, out_path):
                try:
                    os.unlink(p)
                except OSError:
                    pass


# ---------- HTTP jurors (OpenAI-compatible & Gemini) ----------


def _post_with_retry(
    url: str,
    headers: dict,
    payload: dict,
    timeout_s: int,
    max_retries: int,
    retry_delay_s: float,
) -> dict:
    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=timeout_s)
            if r.status_code == 429 or r.status_code >= 500:
                last_err = JurorError(f"HTTP {r.status_code}: {r.text[:300]}")
                time.sleep(retry_delay_s * (2 ** attempt))
                continue
            if r.status_code >= 400:
                raise JurorError(f"HTTP {r.status_code}: {r.text[:500]}")
            return r.json()
        except requests.RequestException as exc:
            last_err = exc
            time.sleep(retry_delay_s * (2 ** attempt))
    raise JurorError(f"HTTP failed after retries: {last_err}")


class OpenAICompatJuror(Juror):
    """Generic OpenAI-compatible chat endpoint (Groq, Z.ai/GLM, DeepSeek, OpenRouter, …)."""

    def _call(self, system_prompt: str, user_prompt: str) -> str:
        assert self.cfg.endpoint and self.cfg.api_key, "endpoint and api_key required"
        payload = {
            "model": self.cfg.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
        }
        # Some providers cap max tokens silently; explicitly request plenty of room.
        if "max_tokens" in self.cfg.extra:
            payload["max_tokens"] = self.cfg.extra["max_tokens"]
        resp = _post_with_retry(
            url=self.cfg.endpoint,
            headers={
                "Authorization": f"Bearer {self.cfg.api_key}",
                "Content-Type": "application/json",
            },
            payload=payload,
            timeout_s=self.cfg.timeout_s,
            max_retries=self.cfg.max_retries,
            retry_delay_s=self.cfg.retry_delay_s,
        )
        return resp["choices"][0]["message"]["content"]


class GeminiJuror(Juror):
    """Google AI Studio (generativelanguage.googleapis.com) REST endpoint."""

    def _call(self, system_prompt: str, user_prompt: str) -> str:
        assert self.cfg.api_key, "GEMINI_API_KEY required"
        base = self.cfg.endpoint or "https://generativelanguage.googleapis.com/v1beta"
        url = f"{base}/models/{self.cfg.model}:generateContent?key={self.cfg.api_key}"
        payload = {
            "systemInstruction": {"role": "system", "parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
                "responseSchema": JUROR_OUTPUT_JSON_SCHEMA,
            },
        }
        resp = _post_with_retry(
            url=url,
            headers={"Content-Type": "application/json"},
            payload=payload,
            timeout_s=self.cfg.timeout_s,
            max_retries=self.cfg.max_retries,
            retry_delay_s=self.cfg.retry_delay_s,
        )
        candidates = resp.get("candidates") or []
        if not candidates:
            raise JurorError(f"Gemini returned no candidates: {str(resp)[:300]}")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text_parts = [p.get("text", "") for p in parts if "text" in p]
        if not text_parts:
            raise JurorError(f"Gemini returned no text: {str(resp)[:300]}")
        return "".join(text_parts)


# ---------- factory + provider presets ----------


PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "claude": {
        "class": ClaudeJuror,
        "default_model": "claude-opus-4-7",
        "env_key": None,  # uses CLI OAuth
    },
    "codex": {
        "class": CodexJuror,
        "default_model": "gpt-5.4",
        "env_key": None,  # uses CLI OAuth (ChatGPT Plus/Pro subscription)
    },
    "gemini": {
        "class": GeminiJuror,
        "default_model": "gemini-2.5-pro",
        "env_key": "GEMINI_API_KEY",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta",
    },
    "groq": {
        "class": OpenAICompatJuror,
        "default_model": "llama-3.3-70b-versatile",
        "env_key": "GROQ_API_KEY",
        "endpoint": "https://api.groq.com/openai/v1/chat/completions",
    },
    "glm": {
        "class": OpenAICompatJuror,
        # glm-4.6 is the stable non-reasoning frontier — much faster than glm-5.1
        # on large prompts (glm-5.1 reasoning hangs on >15k-token diffs in our tests).
        "default_model": "glm-4.6",
        "env_key": "ZAI_API_KEY",
        # Coding Plan subscription endpoint (different from pay-as-you-go /api/paas/v4).
        # Requires an active GLM Coding Plan subscription on the account of ZAI_API_KEY.
        "endpoint": "https://api.z.ai/api/coding/paas/v4/chat/completions",
        "timeout_s": 600,
    },
    "deepseek": {
        "class": OpenAICompatJuror,
        "default_model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
        "endpoint": "https://api.deepseek.com/v1/chat/completions",
    },
    "openai": {
        "class": OpenAICompatJuror,
        "default_model": "gpt-4.1-mini",
        "env_key": "OPENAI_API_KEY",
        "endpoint": "https://api.openai.com/v1/chat/completions",
    },
}


def build_juror(provider: str, juror_id: Optional[str] = None, model: Optional[str] = None) -> Juror:
    if provider not in PROVIDER_PRESETS:
        raise ValueError(
            f"unknown provider '{provider}'. Known: {sorted(PROVIDER_PRESETS.keys())}"
        )
    preset = PROVIDER_PRESETS[provider]
    env = load_env_tokens(Path(".env"))
    api_key: Optional[str] = None
    if preset.get("env_key"):
        api_key = os.environ.get(preset["env_key"]) or env.get(preset["env_key"])
        if not api_key:
            raise JurorError(
                f"{provider}: {preset['env_key']} not found in environment or .env"
            )
    cfg = JurorConfig(
        juror_id=juror_id or provider,
        model=model or preset["default_model"],
        api_key=api_key,
        endpoint=preset.get("endpoint"),
        timeout_s=preset.get("timeout_s", 300),
    )
    cls = preset["class"]
    return cls(cfg)


# ---------- orchestrator ----------


def run_jury(
    jurors: list[Juror],
    candidates: list[Candidate],
    protocol_text: str,
    protocol_version: str,
    output_dir: Path,
    diff_by_pr: Optional[dict[str, dict[str, str]]] = None,
    log=print,
) -> dict[str, int]:
    """Run each juror on each candidate. Write `jury/<juror_id>.jsonl`.

    Returns: {juror_id: successful_labelings_count}
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    system_prompt = build_system_prompt(protocol_text)

    for juror in jurors:
        out_path = output_dir / f"{juror.juror_id}.jsonl"
        errors_path = output_dir / f"{juror.juror_id}.errors.jsonl"
        ok = 0
        errs = 0
        with out_path.open("w") as fout, errors_path.open("w") as ferr:
            for i, cand in enumerate(candidates):
                # Prefer explicit diff_by_pr param; else use diffs stored on the candidate.
                per_file = (diff_by_pr or {}).get(cand.metadata.pr_id)
                if per_file is None:
                    per_file = {
                        f.path: f.diff for f in cand.files if f.diff
                    } or None
                user_prompt = build_user_prompt(cand, diff_by_file=per_file)
                try:
                    out = juror.label(cand, system_prompt, user_prompt, protocol_version)
                except Exception as exc:  # broad by design — keep the run going
                    errs += 1
                    ferr.write(
                        json.dumps(
                            {
                                "pr_id": cand.metadata.pr_id,
                                "juror_id": juror.juror_id,
                                "error": str(exc)[:500],
                                "timestamp": _now_iso(),
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    log(f"[jury] {juror.juror_id} FAILED on {cand.metadata.pr_id}: {exc}")
                    continue
                fout.write(json.dumps(out.model_dump(mode="json"), ensure_ascii=False) + "\n")
                ok += 1
                if (i + 1) % 5 == 0:
                    log(f"[jury] {juror.juror_id}: {i+1}/{len(candidates)} labeled")
        log(f"[jury] {juror.juror_id} done: ok={ok} errors={errs} -> {out_path}")
        counts[juror.juror_id] = ok
    return counts


def load_protocol_text(path: Path = Path("golden_dataset/labeling_protocol.md")) -> tuple[str, str]:
    """Read protocol markdown + extract the version from the header line."""
    text = path.read_text()
    version = "v1"
    for line in text.splitlines()[:20]:
        if line.startswith("**Версия:**"):
            # e.g.: **Версия:** v1 (2026-04-20) ...
            pieces = line.split()
            for p in pieces:
                if p.startswith("v") and any(ch.isdigit() for ch in p):
                    version = p
                    break
            break
    return text, version
