"""Build ablation variants of the v2.1+v16 bundle jar by modifying prompt resources.

Targets `BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md` (the v2.1
prompt with ETGPO+Vanderbilt modifications). Other prompt resources are left
untouched.

Modes (each produces a new jar):
  - full              : unchanged (reference / sanity)
  - no_fewshot        : drop "FEW-SHOT ПРИМЕРЫ" section
  - no_invariants     : drop "МАТРИЦА ИНВАРИАНТОВ + КРОСС-ФАЙЛОВЫЕ ТРИГГЕРЫ"
                        section (central v2.1 modification — ablating it tests
                        whether the matrix is what drives precision premium)
  - no_internal_proto : drop "ВНУТРЕННИЙ ПРОТОКОЛ МЫШЛЕНИЯ" section
  - trim_50           : keep first 50 % of lines

Compliance: ablation jars run on whichever backbone the dryrun pod is currently
configured with (GigaChat-2-Max or Qwen-3-5) — same backbone as parent
measurement ([[feedback-no-claude-in-prod]]). Deploy via helm upgrade /
kubectl rollout restart per [[feedback-helm-upgrade-not-set-image]].
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

DEFAULT_PROMPT_ENTRY = "BOOT-INF/classes/prompts/review/ReviewFirstViewPrompt.md"

# Mode → substring matched against H1 header lines (case-sensitive, single-line)
_MODE_SECTION: dict[str, str] = {
    "no_fewshot": "FEW-SHOT",
    "no_invariants": "ИНВАРИАНТОВ",
    "no_internal_proto": "ВНУТРЕННИЙ ПРОТОКОЛ",
}


def read_prompt_from_jar(jar_path: str, entry_path: str) -> str:
    """Return the textual content of entry_path inside the jar."""
    with zipfile.ZipFile(jar_path) as z:
        return z.read(entry_path).decode("utf-8")


def write_prompt_to_jar(
    src_jar: str,
    dst_jar: str,
    entry_path: str,
    new_content: str,
) -> None:
    """Copy src_jar to dst_jar, replacing entry_path with new_content.

    Other entries are preserved byte-for-byte. dst_jar is overwritten if it exists.
    """
    src = Path(src_jar)
    dst = Path(dst_jar)
    if dst.exists():
        dst.unlink()

    with zipfile.ZipFile(src) as z_in, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z_out:
        for item in z_in.infolist():
            if item.filename == entry_path:
                z_out.writestr(item.filename, new_content.encode("utf-8"))
            else:
                z_out.writestr(item, z_in.read(item.filename))


def _drop_section_by_substring(text: str, section_substr: str) -> str:
    """Drop an H1 section whose header contains `section_substr`, plus all body
    lines until the next H1 (or EOF)."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    in_drop = False
    for line in lines:
        stripped = line.lstrip()
        is_h1 = stripped.startswith("# ") and not stripped.startswith("## ")
        if is_h1:
            if section_substr in line:
                in_drop = True
                continue
            else:
                in_drop = False
        if not in_drop:
            out.append(line)
    return "".join(out)


def apply_ablation(prompt: str, mode: str) -> str:
    """Apply one of the 5 ablation modes to the prompt's text.

    Modes: full, no_fewshot, no_invariants, no_internal_proto, trim_50.
    """
    if mode == "full":
        return prompt
    if mode == "trim_50":
        lines = prompt.splitlines(keepends=True)
        return "".join(lines[: len(lines) // 2])
    if mode in _MODE_SECTION:
        return _drop_section_by_substring(prompt, _MODE_SECTION[mode])
    raise ValueError(f"unknown mode: {mode!r}")


def build_ablation_bundle(
    src_jar: str,
    dst_jar: str,
    prompt_entry: str,
    mode: str,
) -> None:
    """Build an ablation bundle by transforming `prompt_entry` per `mode`."""
    original = read_prompt_from_jar(src_jar, prompt_entry)
    modified = apply_ablation(original, mode)
    write_prompt_to_jar(src_jar, dst_jar, prompt_entry, modified)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src-jar", required=True)
    ap.add_argument("--out-dir", required=True, help="dir for produced ablation jars")
    ap.add_argument("--prompt-entry", default=DEFAULT_PROMPT_ENTRY,
                    help="JAR-relative path to prompt file")
    ap.add_argument(
        "--modes",
        nargs="+",
        default=["full", "no_fewshot", "no_invariants", "no_internal_proto", "trim_50"],
    )
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for mode in args.modes:
        dst = out_dir / f"bundle-{mode}.jar"
        build_ablation_bundle(args.src_jar, str(dst), args.prompt_entry, mode)
        # Size delta for sanity
        src_size = Path(args.src_jar).stat().st_size
        dst_size = dst.stat().st_size
        delta = dst_size - src_size
        print(f"[ablation] built {dst.name}  size={dst_size}  Δvssrc={delta:+}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
