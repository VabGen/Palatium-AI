#!/usr/bin/env python
"""Keep ``AUDIT_PROMPT_REVISIONS`` in sync with the prompt files it audits.

The registry is the audit SoT for prompts touched by the CTCO/liveliness work: a prompt
edit without a new pin means the pin no longer describes the deployed text. This used to be
maintained by hand, and two pins (2026-11-17) ended up pointing at content that no longer
existed while thirteen others were computed from CRLF bytes and therefore matched only on the
machine that wrote them. The tool exists so the mechanical half (recompute) is never done by
eye, and so CI can ask "are the pins current?" in one command.

    uv run python scripts/refresh_prompt_pins.py --check     # exit 1 if any pin is stale
    uv run python scripts/refresh_prompt_pins.py --write     # rewrite sha256 + changed_on

``--write`` does not decide *whether* a prompt change was legitimate — that is the reviewer's
job (ADR-0010). It records the new content and the date the pin was refreshed.
"""

from __future__ import annotations

import argparse
import re
import sys

from collections.abc import Callable
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from palatium_ai.application.agents.evals.prompt_revisions import (  # noqa: E402 - path bootstrap above
    AUDIT_PROMPT_REVISIONS,
    PromptRevision,
    file_sha256,
)

REGISTRY_PATH = _ROOT / "src" / "palatium_ai" / "application" / "agents" / "evals" / "prompt_revisions.py"


def stale(
    revisions: tuple[PromptRevision, ...],
    *,
    hasher: Callable[[str], str] = file_sha256,
) -> list[PromptRevision]:
    """Revisions whose recorded pin no longer matches the file on disk."""
    return [revision for revision in revisions if hasher(revision.relative_path) != revision.sha256]


def refresh(
    text: str,
    revisions: tuple[PromptRevision, ...],
    *,
    hasher: Callable[[str], str] = file_sha256,
    dates: dict[str, str] | None = None,
) -> tuple[str, list[str]]:
    """Rewrite pin for every stale revision; return new text and changed ids.

    Each entry is located by its ``prompt_id`` and rewritten in place, so formatting outside
    the pin/date lines is preserved — a pin refresh must not look like a code change in review.

    ``changed_on`` is **not** touched by default. Recomputing a pin after a hashing-basis fix
    (line-ending normalisation) is not a prompt change, and dating it as one would put a false
    statement into the audit trail. Only ids passed in ``dates`` get a new date.
    """
    dates = dates or {}
    changed: list[str] = []
    for revision in revisions:
        actual = hasher(revision.relative_path)
        if actual == revision.sha256:
            continue
        entry = re.compile(
            r'(PromptRevision\(\s*prompt_id="' + re.escape(revision.prompt_id) + r'",.*?\n    \),)',
            re.DOTALL,
        )
        match = entry.search(text)
        if match is None:
            raise SystemExit(f"registry entry for {revision.prompt_id!r} not found — was it deleted?")
        block = match.group(1)
        rewritten = block.replace(f'sha256="{revision.sha256}"', f'sha256="{actual}"')
        if rewritten == block:
            raise SystemExit(f"pin for {revision.prompt_id!r} is defined outside its entry block")
        if revision.prompt_id in dates:
            rewritten = re.sub(r'changed_on="\d{4}-\d{2}-\d{2}"', f'changed_on="{dates[revision.prompt_id]}"', rewritten)
        text = text[: match.start(1)] + rewritten + text[match.end(1) :]
        changed.append(revision.prompt_id)
    return text, changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="exit 1 if any pin is stale")
    mode.add_argument("--write", action="store_true", help="rewrite stale pins in place")
    parser.add_argument(
        "--date",
        action="append",
        default=[],
        metavar="PROMPT_ID=YYYY-MM-DD",
        help="set changed_on for a prompt whose *content* changed (repeatable); defaults to untouched",
    )
    args = parser.parse_args(argv)
    dates = _parse_dates(args.date)

    pending = stale(AUDIT_PROMPT_REVISIONS)
    if args.check:
        if not pending:
            print(f"prompt pins: {len(AUDIT_PROMPT_REVISIONS)} current")
            return 0
        for revision in pending:
            print(f"STALE {revision.prompt_id:<24} {revision.relative_path}")
        print("prompt pins: run `uv run python scripts/refresh_prompt_pins.py --write` after reviewing the prompt diff")
        return 1

    if not pending:
        print(f"prompt pins: already current ({len(AUDIT_PROMPT_REVISIONS)} entries)")
        return 0

    text, changed = refresh(
        REGISTRY_PATH.read_text(encoding="utf-8"),
        AUDIT_PROMPT_REVISIONS,
        dates=dates,
    )
    REGISTRY_PATH.write_text(text, encoding="utf-8", newline="\n")
    for prompt_id in changed:
        suffix = f" (changed_on={dates[prompt_id]})" if prompt_id in dates else ""
        print(f"REPIN {prompt_id}{suffix}")
    print(f"prompt pins: {len(changed)} updated")
    return 0


def _parse_dates(pairs: list[str]) -> dict[str, str]:
    """``["a.system=2026-11-18"]`` → ``{"a.system": "2026-11-18"}``, validating the date shape."""
    dates: dict[str, str] = {}
    for pair in pairs:
        prompt_id, _, value = pair.partition("=")
        if not prompt_id or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise SystemExit(f"--date expects PROMPT_ID=YYYY-MM-DD, got {pair!r}")
        dates[prompt_id] = value
    return dates


if __name__ == "__main__":
    sys.exit(main())
