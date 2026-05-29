"""File-extension based language detection for PR diffs.

Returns a normalized language tag. Unknown extensions fall into "other"; we keep
the raw extension alongside so the dataset can be re-classified later if a new
language becomes important.
"""

from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath
from typing import Iterable, Optional

# Extension → canonical language tag. Keep lowercase.
_EXTENSION_MAP: dict[str, str] = {
    # JVM
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".scala": "scala",
    ".groovy": "groovy",
    # Python
    ".py": "python",
    ".pyi": "python",
    # JS/TS
    ".js": "js",
    ".jsx": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".ts": "ts",
    ".tsx": "ts",
    # Go / Rust / C family
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    # .NET
    ".cs": "csharp",
    ".vb": "vbnet",
    ".fs": "fsharp",
    # Other mainstream
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".m": "objc",
    ".mm": "objc",
    ".dart": "dart",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hs": "haskell",
    ".lua": "lua",
    ".pl": "perl",
    ".r": "r",
    ".jl": "julia",
    ".clj": "clojure",
    # Shell / config / data
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".ps1": "powershell",
    ".sql": "sql",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".xml": "xml",
    ".proto": "proto",
    ".tf": "terraform",
    ".hcl": "hcl",
    # Web
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".less": "less",
    ".vue": "vue",
    ".svelte": "svelte",
    # Docs / meta
    ".md": "markdown",
    ".rst": "rst",
    ".tex": "latex",
}

# Language tags treated as "code" when voting for the primary language of a PR.
# Excludes pure docs/config so a PR that tweaks yaml + java is classified as java.
_CODE_LANGUAGES: frozenset[str] = frozenset(
    {
        "java", "kotlin", "scala", "groovy",
        "python", "js", "ts",
        "go", "rust", "c", "cpp",
        "csharp", "vbnet", "fsharp",
        "ruby", "php", "swift", "objc", "dart",
        "elixir", "erlang", "haskell", "lua", "perl", "r", "julia", "clojure",
        "shell", "powershell", "sql",
        "vue", "svelte",
    }
)

TEST_PATH_HINTS: tuple[str, ...] = (
    "/test/", "/tests/", "/__tests__/", "/spec/",
    "_test.", ".test.", ".spec.", "Test.java", "Tests.java", "Spec.scala",
)


def detect_language(path: str) -> str:
    """Return canonical language tag for one file path. 'other' if unknown."""
    ext = PurePosixPath(path).suffix.lower()
    return _EXTENSION_MAP.get(ext, "other")


def is_test_path(path: str) -> bool:
    """Heuristic: does this path look like test code?"""
    lower = "/" + path.lower()  # prepend so "spec/..." matches "/spec/"
    return any(hint.lower() in lower for hint in TEST_PATH_HINTS)


def primary_language(
    paths_with_changes: Iterable[tuple[str, int]],
) -> Optional[str]:
    """Pick the dominant language of a PR by total changed lines across non-test code files.

    Input: iterable of (path, changed_lines). If no code files are changed,
    falls back to the most common non-code language (docs/config).
    """
    paths_with_changes = list(paths_with_changes)
    code_counts: Counter[str] = Counter()
    all_counts: Counter[str] = Counter()
    for path, changed in paths_with_changes:
        lang = detect_language(path)
        all_counts[lang] += changed
        if lang in _CODE_LANGUAGES and not is_test_path(path):
            code_counts[lang] += changed
    if code_counts:
        return code_counts.most_common(1)[0][0]
    if all_counts:
        return all_counts.most_common(1)[0][0]
    return None


def language_distribution(
    paths_with_changes: Iterable[tuple[str, int]],
) -> dict[str, int]:
    """Total changed lines per language across all files (including tests/docs)."""
    dist: Counter[str] = Counter()
    for path, changed in paths_with_changes:
        dist[detect_language(path)] += changed
    return dict(dist)
