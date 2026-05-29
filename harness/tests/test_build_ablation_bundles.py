import zipfile

import pytest

from harness.build_ablation_bundles import (
    apply_ablation,
    build_ablation_bundle,
    read_prompt_from_jar,
    write_prompt_to_jar,
)


@pytest.fixture
def sample_jar(tmp_path):
    p = tmp_path / "sample.jar"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(
            "BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md",
            SAMPLE_PROMPT,
        )
        z.writestr("BOOT-INF/classes/other.properties", "key=value\n")
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
    return p


SAMPLE_PROMPT = """\
# РОЛЬ

Ты ревьюер.

# 🧭 МАТРИЦА ИНВАРИАНТОВ + КРОСС-ФАЙЛОВЫЕ ТРИГГЕРЫ

- Инвариант 1
- Инвариант 2

# 🧠 ВНУТРЕННИЙ ПРОТОКОЛ МЫШЛЕНИЯ (CoT + ReAct) — СТРОГО НЕ ВЫВОДИ

Шаг 1: подумать.
Шаг 2: проверить.

# 🧪 FEW-SHOT ПРИМЕРЫ (ЭТАЛОН)

## Пример 1
Input: foo
Output: bar

# 📤 ФОРМАТ ВЫВОДА (НЕИЗМЕННЫЙ)

JSON формат.
"""


def test_read_prompt_returns_exact_content(sample_jar):
    content = read_prompt_from_jar(
        str(sample_jar), "BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md"
    )
    assert content == SAMPLE_PROMPT


def test_write_prompt_updates_entry_preserving_others(sample_jar, tmp_path):
    out = tmp_path / "modified.jar"
    write_prompt_to_jar(
        src_jar=str(sample_jar),
        dst_jar=str(out),
        entry_path="BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md",
        new_content="NEW CONTENT",
    )
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert "BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md" in names
        assert "BOOT-INF/classes/other.properties" in names
        assert "META-INF/MANIFEST.MF" in names
        assert z.read(
            "BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md"
        ).decode() == "NEW CONTENT"
        assert z.read("BOOT-INF/classes/other.properties").decode() == "key=value\n"


def test_apply_ablation_full_is_identity():
    assert apply_ablation(SAMPLE_PROMPT, "full") == SAMPLE_PROMPT


def test_apply_ablation_no_fewshot_drops_examples_section():
    out = apply_ablation(SAMPLE_PROMPT, "no_fewshot")
    assert "FEW-SHOT ПРИМЕРЫ" not in out
    assert "Пример 1" not in out
    # other sections preserved
    assert "МАТРИЦА ИНВАРИАНТОВ" in out
    assert "ВНУТРЕННИЙ ПРОТОКОЛ" in out
    assert "ФОРМАТ ВЫВОДА" in out


def test_apply_ablation_no_invariants_drops_matrix():
    out = apply_ablation(SAMPLE_PROMPT, "no_invariants")
    assert "МАТРИЦА ИНВАРИАНТОВ" not in out
    assert "Инвариант 1" not in out
    # other sections preserved
    assert "FEW-SHOT" in out
    assert "ВНУТРЕННИЙ ПРОТОКОЛ" in out


def test_apply_ablation_no_internal_proto_drops_thinking_section():
    out = apply_ablation(SAMPLE_PROMPT, "no_internal_proto")
    assert "ВНУТРЕННИЙ ПРОТОКОЛ" not in out
    assert "Шаг 1: подумать" not in out
    # other sections preserved
    assert "FEW-SHOT" in out
    assert "МАТРИЦА ИНВАРИАНТОВ" in out


def test_apply_ablation_trim_50_halves_line_count():
    lines = SAMPLE_PROMPT.splitlines(keepends=True)
    out = apply_ablation(SAMPLE_PROMPT, "trim_50")
    out_lines = out.splitlines(keepends=True)
    assert len(out_lines) == len(lines) // 2


def test_apply_ablation_preserves_h2_under_other_h1():
    # H2 sections (## ...) under preserved H1 should NOT be removed when we
    # ablate a different H1 by substring.
    txt = "# A\nbody A\n## A2 with FEW-SHOT in name but H2\nstill A\n# B\nbody B\n"
    out = apply_ablation(txt, "no_fewshot")
    # H2 with FEW-SHOT in name should be kept (only H1 sections are dropped)
    assert "A2 with FEW-SHOT in name but H2" in out
    # All sections still present
    assert "body A" in out
    assert "body B" in out


def test_apply_ablation_unknown_mode_raises():
    with pytest.raises(ValueError, match="unknown mode"):
        apply_ablation(SAMPLE_PROMPT, "bogus")


def test_build_ablation_bundle_end_to_end(sample_jar, tmp_path):
    out = tmp_path / "bundle-no_fewshot.jar"
    build_ablation_bundle(
        src_jar=str(sample_jar),
        dst_jar=str(out),
        prompt_entry="BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md",
        mode="no_fewshot",
    )
    assert out.exists()
    with zipfile.ZipFile(out) as z:
        content = z.read(
            "BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md"
        ).decode()
    assert "FEW-SHOT ПРИМЕРЫ" not in content
    assert "МАТРИЦА ИНВАРИАНТОВ" in content
