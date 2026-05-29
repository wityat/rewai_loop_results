# golden_dataset/ — JSONL schema reference

Single source of truth: `harness/schemas.py` (Pydantic v2 models).
Per-PR semantics: `golden_dataset/labeling_protocol.md` (§§ 2–6).

The corpus content itself (`main_jury_truth_v5.jsonl` and predecessors `v3/v4/v5_new/v5_extension`) is **not** shipped in this release — it contains diffs from 52 real enterprise pull requests inside the closed corporate contour. The schema below lets an external team construct an equivalent corpus on its own PRs.

---

## File layout (when the corpus is materialised internally)

```
golden_dataset/
├── candidates*.jsonl                  # working PR-selection records (excluded from release)
├── selection_*.jsonl                  # final 52-PR stratification logs (excluded)
├── gold_of_gold_jury_truth_v3.jsonl   # human gold-of-gold subset (excluded)
├── main_jury_truth_v5.jsonl           # CANONICAL ground truth (excluded)
├── labeling_protocol.md               # methodology (included)
└── SCHEMA.md                          # this file (included)
```

After anonymisation in this release, every `pr_id` in `reports/*.json` / `reports/*.md` is rewritten to `pr-001`..`pr-052` (deterministic mapping kept locally; see SECURITY_AUDIT.md § 2).

---

## 1. Enumerations

All `str`-valued enums; case-sensitive; values match the Pydantic enum definitions in `harness/schemas.py`.

### `Severity` (4-level)
```
CRITICAL   level=4    blocker / production-down
MAJOR      level=3    must-fix before merge
MINOR      level=2    nice-to-fix
INFO       level=1    advisory note
```
3-level agents (like rewAI baseline) collapse CRITICAL → MAJOR via `Severity.collapse_to_3level()`.

### `Category` (7 buckets, in priority order)
```
SECURITY       priority=7    D-SEC class per labeling_protocol § 2.1
BUG            priority=6    D-BUG
PERFORMANCE    priority=5    D-PERF
CORRECTNESS    priority=4    D-CORRECT (bizns-contract)
ARCHITECTURE   priority=3    D-ARCH
TESTING        priority=2    D-TEST
STYLE          priority=1    NOT a defect by default; see labeling_protocol § 2.2
```

### `Source`
```
HISTORICAL_REVIEW    finding lifted from real human review comment
JUROR                produced by an LLM juror
ADJUDICATION         introduced/modified by the student-arbiter
```

### `Verdict` (set by adjudicator)
```
ACCEPTED        juror finding accepted as-is
RECLASSIFIED    accepted but severity/category changed
REJECTED        not a real defect
```

### `ChangeType`
`FEATURE | BUGFIX | REFACTOR | HOTFIX | DOCS | CHORE | TEST | UNKNOWN`

### `SizeBucket`
`XS (<50 loc) | S (50–200) | M (200–500) | L (500–1000) | XL (>1000)`

### `CommentsBucket`
`0 | 1-3 | 4-10 | 11+` — counts HUMAN review comments only.

### `DepthHint`
`style_only | mixed | logic_heavy | unknown`

---

## 2. Ground-truth records

### 2.1. `Finding`
A single defect annotation. JSONL-encoded one per line *or* nested inside `JurorOutput.findings` / `GroundTruth.findings`.

| Field | Type | Notes |
|---|---|---|
| `finding_id` | `str` | unique within `(pr_id, juror_id)` |
| `file` | `str` | repo-relative path |
| `line_start` | `int` | 1-indexed, inclusive |
| `line_end` | `int` | inclusive; must be `>= line_start` |
| `category` | `Category` | see § 1 |
| `severity` | `Severity` | see § 1 |
| `is_defect` | `bool` | `false` only when the record documents a non-defect (e.g. STYLE) for completeness |
| `source` | `Source` | provenance |
| `historical_comment_id` | `str?` | when `source = HISTORICAL_REVIEW` |
| `original_severity` | `str?` | raw severity label as fetched from Bitbucket/GitLab (e.g. `"blocker"`) before normalisation |
| `verdict` | `Verdict?` | set by adjudicator if applicable |
| `reason` | `str` | free-text rationale, ≥ 1 char |
| `confidence` | `float` | `[0.0, 1.0]` |

### 2.2. `JurorOutput`
One LLM juror's pass over one PR.

| Field | Type | Notes |
|---|---|---|
| `pr_id` | `str` | format `gitlab:<project_id>/<repo>!<MR>` or `bitbucket:<NS>/<repo>!<MR>` — in release artefacts, anonymised to `pr-NNN` |
| `juror_id` | `str` | e.g. `claude-opus-4-7`, `codex-gpt-5`, `glm-4-6` |
| `protocol_version` | `str` | e.g. `v1` |
| `timestamp` | `str` | ISO-8601 |
| `findings` | `list[Finding]` | see § 2.1 |

### 2.3. `GroundTruth`
Adjudicated ground truth for one PR (the row used to score agents).

| Field | Type | Notes |
|---|---|---|
| `pr_id` | `str` | as above |
| `protocol_version` | `str` | |
| `findings` | `list[Finding]` | adjudicated |
| `jury_composition` | `list[str]` | juror_ids that voted on this PR |
| `adjudicated_count` | `int` | # findings touched by the student-arbiter |

---

## 3. Agent run records (input to the scoring harness)

### 3.1. `AgentComment`
One comment produced by an agent under evaluation.

| Field | Type | Notes |
|---|---|---|
| `comment_id` | `str` | unique within `(agent_id, pr_id)` |
| `file` | `str` | |
| `line_start` | `int` | |
| `line_end` | `int` | must be `>= line_start` |
| `severity` | `Severity` | |
| `category` | `Category?` | optional — rewAI baseline may not emit one |
| `text` | `str` | |
| `confidence` | `float?` | when the agent self-reports it |
| `latency_ms` | `int?` | per-comment latency, if tracked |

### 3.2. `AgentRun`
All comments produced by one agent across the dataset (the `.jsonl` file usually flattens this to one `AgentComment` per line with a leading `pr_id` field).

| Field | Type | Notes |
|---|---|---|
| `agent_id` | `str` | e.g. `rewai-baseline`, `agent-v1`, `qwen-v2.1` |
| `dataset_id` | `str` | golden dataset revision tag |
| `comments_per_pr` | `dict[str, list[AgentComment]]` | key = `pr_id` |

---

## 4. Metric records (output of `harness.llm_judge_matcher` / `harness.metrics`)

`MetricResult` aggregates one agent's score on one dataset. Per-category / per-severity breakdown lives under `by_category` and `by_severity`.

| Field | Type | Notes |
|---|---|---|
| `agent_id` | `str` | |
| `dataset_id` | `str` | |
| `n_prs` | `int` | |
| `n_gt_defects` | `int` | total ground-truth defects across `n_prs` |
| `n_agent_comments` | `int` | |
| `tp`, `fp`, `fn` | `int` | |
| `precision`, `recall`, `fpr` | `float` | `fpr = FP / (FP + TP)` per protocol — "share of noise among output" |
| `severity_accuracy_strict` | `float` | exact match, with CRITICAL→MAJOR collapse for 3-level agents |
| `severity_mae` | `float` | mean absolute error on ordinal 1..4 scale |
| `latency_p50_ms`, `latency_p95_ms` | `float?` | |
| `by_category` | `dict[str, CategoryMetric]` | `precision/recall/tp/fp/fn` |
| `by_severity` | `dict[str, SeverityMetric]` | same shape |

---

## 5. PR-metadata records (used during dataset construction)

### 5.1. `ReviewComment`
A human-reviewer comment as fetched from Bitbucket/GitLab — input to `Source.HISTORICAL_REVIEW` findings.

| Field | Type | Notes |
|---|---|---|
| `comment_id` | `str` | |
| `author` | `str` | |
| `file` | `str?` | None when comment is general (not anchored) |
| `line_start`, `line_end` | `int?` | |
| `text` | `str` | |
| `severity_label` | `str?` | raw provider label (unnormalised) |
| `created_at` | `str?` | |
| `commented_context` | `str?` | ±20 lines around `line_start` at `commented_commit` |
| `commented_commit` | `str?` | sha used to fetch `commented_context` |

### 5.2. `ChangedFile`
One changed file in a PR diff.

### 5.3. `PRMetadata`
Aggregated metadata: `change_type`, `size_bucket`, `language_distribution`, comment counts, etc. Drives stratified sampling in `harness.selector`.

### 5.4. `Candidate` / `CandidateTags`
Working records used by the selector when constructing the v5 stratified sample. Excluded from the release (they embed source-tree paths).

---

## 6. Conventions

- One JSON object per line; UTF-8; no trailing comma.
- All timestamps ISO-8601.
- All `pr_id` strings in the **release** artefacts use `pr-NNN`; the raw `gitlab:`/`bitbucket:` form is the internal canonical form.
- `protocol_version` is bumped whenever `labeling_protocol.md` changes a definition that would alter past annotations.

---

For the full annotation rubric (defect taxonomy, edge cases, adjudication rules, defensive examples), read `labeling_protocol.md`.
