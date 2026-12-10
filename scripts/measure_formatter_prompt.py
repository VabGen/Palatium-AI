#!/usr/bin/env python3
# scripts/measure_formatter_prompt.py

r"""Measure the Formatter prompt by block, and find text that appears twice.

A prompt is paid on every turn, so "the prompt grew" must be attributable to a block and a
commit, not to a feeling. The script reads the *composed* prompt (never a copy of the
source text), splits it on its own ``##`` headings, and counts tokens per block with the
same counter the budget test uses.

    uv run python scripts/measure_formatter_prompt.py
    uv run python scripts/measure_formatter_prompt.py --rev f52af1b --rev 4c6a545

A historical revision is loaded from ``git show <rev>:<path>`` into a temporary module. The
helpers it imports (``shape_rules``, ``assistant_identity``) are the current tree's; for a
revision where those files differ the historical number is approximate and the script says
so by printing the diff stat of the helper modules.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile

from dataclasses import dataclass
from pathlib import Path

_PROMPTS_PATH = "src/palatium_ai/application/agents/formatter/prompts.py"
_HELPERS = (
    "src/palatium_ai/application/agents/formatter/shape_rules.py",
    "src/palatium_ai/domain/policies/assistant_identity.py",
)

from palatium_ai.core.context.tokens import count_tokens  # noqa: E402

_HEADING_RE = re.compile(r"^(?P<hashes>##|###) (?P<title>.+)$", re.MULTILINE)
_NORMALIZE_RE = re.compile(r"^[\s>*\-–—•\d.)]+")
_SPACES_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n{2,}")


@dataclass(frozen=True, slots=True)
class Block:
    title: str
    tokens: int
    chars: int


def _load_current() -> tuple[str, str]:
    from palatium_ai.application.agents.formatter import prompts

    return "worktree", prompts.FORMATTER_SCHEMA_PROMPT


def _git() -> str:
    path = shutil.which("git")
    if path is None:
        msg = "git is not on PATH"
        raise RuntimeError(msg)
    return path


def _load_rev(rev: str) -> tuple[str, str]:
    source = subprocess.run(  # noqa: S603 - resolved executable, fixed argv, no shell
        [_git(), "show", f"{rev}:{_PROMPTS_PATH}"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"prompts_{rev}.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(f"p8_prompts_{rev.replace('-', '_')}", path)
        if spec is None or spec.loader is None:
            msg = f"cannot load prompts at {rev}"
            raise RuntimeError(msg)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return rev, str(module.FORMATTER_SCHEMA_PROMPT)


def split_blocks(prompt: str) -> list[Block]:
    """Split on the prompt's own ``##`` / ``###`` headings; the preamble is the first block."""
    starts = [
        (match.start(), f"{match.group('hashes')} {match.group('title').strip()}")
        for match in _HEADING_RE.finditer(prompt)
        # A line that *starts a heading with markup* is an example inside ICON POLICY,
        # not a section of its own (``## <icon name="NAME"/> Title``).
        if not match.group("title").lstrip().startswith("<")
    ]
    if not starts:
        return [Block("(whole prompt)", count_tokens(prompt), len(prompt))]
    blocks: list[Block] = []
    preamble = prompt[: starts[0][0]]
    if preamble.strip():
        blocks.append(Block("(preamble)", count_tokens(preamble), len(preamble)))
    for index, (start, title) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(prompt)
        chunk = prompt[start:end]
        blocks.append(Block(title, count_tokens(chunk), len(chunk)))
    return blocks


def duplicate_lines(prompt: str) -> dict[str, list[str]]:
    """Lines that repeat inside the prompt, keyed by normalized text.

    The value lists the heading each copy sits under, so a duplicate is actionable:
    one rule stated twice in two sections is what this is for.
    """
    seen: dict[str, list[str]] = {}
    heading = "(preamble)"
    for raw in prompt.splitlines():
        if raw.startswith("## "):
            heading = raw[3:].strip()
            continue
        text = _SPACES_RE.sub(" ", _NORMALIZE_RE.sub("", raw)).strip().lower()
        if len(text) < 24:
            continue
        seen.setdefault(text, []).append(heading)
    return {text: headings for text, headings in seen.items() if len(headings) > 1}


def duplicate_sentences(prompt: str) -> dict[str, list[str]]:
    """Sentences (40+ chars) that appear more than once, with their headings.

    Line-level repetition catches copy-paste; sentence-level repetition catches the same
    rule rephrased in two sections, which is the expensive kind.
    """
    seen: dict[str, list[str]] = {}
    heading = "(preamble)"
    for raw in prompt.splitlines():
        if _HEADING_RE.match(raw):
            heading = raw.strip()
            continue
        for piece in _SENTENCE_SPLIT_RE.split(raw):
            text = _SPACES_RE.sub(" ", _NORMALIZE_RE.sub("", piece)).strip().lower()
            if len(text) < 40:
                continue
            seen.setdefault(text, []).append(heading)
    return {text: headings for text, headings in seen.items() if len(headings) > 1}


def example_sizes() -> dict[str, int]:
    """Tokens per few-shot snippet, so growth is attributable to one example."""
    from palatium_ai.application.agents.formatter import prompts

    sizes: dict[str, int] = {}
    for label, snippet in (*prompts.SCHEMA_SHAPE_EXAMPLES, *prompts.MARKDOWN_SHAPE_EXAMPLES):
        key = f"{label}"
        sizes[key] = sizes.get(key, 0) + count_tokens(snippet)
    return sizes


def _print_report(label: str, prompt: str) -> dict[str, object]:
    blocks = split_blocks(prompt)
    total = count_tokens(prompt)
    print(f"\n## {label}: {total} tokens, {len(prompt)} chars")
    print("| block | tokens | chars | share |")
    print("| --- | ---: | ---: | ---: |")
    for block in blocks:
        share = block.tokens / total if total else 0.0
        print(f"| {block.title} | {block.tokens} | {block.chars} | {share:.1%} |")

    duplicates = duplicate_lines(prompt)
    if duplicates:
        print("\nrepeated lines (normalized, appearing under >1 heading):")
        for text, headings in sorted(duplicates.items(), key=lambda item: (-len(item[1]), item[0]))[:12]:
            print(f"- {text[:110]!r} → {', '.join(headings)}")
    else:
        print("\nrepeated lines: none")

    repeated = duplicate_sentences(prompt)
    if repeated:
        print("\nrepeated sentences (40+ chars, appearing more than once):")
        for text, headings in sorted(repeated.items(), key=lambda item: (-len(item[1]), item[0]))[:12]:
            print(f"- {text[:120]!r} → {', '.join(headings)}")
    else:
        print("repeated sentences: none")
    return {
        "label": label,
        "total_tokens": total,
        "total_chars": len(prompt),
        "blocks": [{"title": block.title, "tokens": block.tokens, "chars": block.chars} for block in blocks],
        "duplicate_lines": duplicates,
        "duplicate_sentences": repeated,
    }


def _helper_diff(revs: list[str]) -> None:
    for rev in revs:
        stat = subprocess.run(  # noqa: S603 - resolved executable, fixed argv, no shell
            [_git(), "diff", "--stat", rev, "HEAD", "--", *_HELPERS],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout.strip()
        if stat:
            print(f"\n[note] helpers differ between {rev} and worktree — historical tokens are approximate:")
            print(stat)
        else:
            print(f"\n[note] helpers identical between {rev} and worktree")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rev", action="append", default=[], help="git revision to measure (repeatable)")
    parser.add_argument("--examples", action="store_true", help="print tokens per few-shot snippet")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    reports: list[dict[str, object]] = []
    prompt = _load_current()[1]
    reports.append(_print_report("worktree (HEAD)", prompt))
    if args.examples:
        print("\n## tokens per example (schema + markdown paths)")
        print("| example | tokens |")
        print("| --- | ---: |")
        for name, size in sorted(example_sizes().items(), key=lambda item: -item[1]):
            print(f"| {name} | {size} |")
    for rev in args.rev:
        rev_label, rev_prompt = _load_rev(rev)
        reports.append(_print_report(rev_label, rev_prompt))
    if args.rev:
        _helper_diff(list(args.rev))
    if args.json_out is not None:
        args.json_out.write_text(json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.json_out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
