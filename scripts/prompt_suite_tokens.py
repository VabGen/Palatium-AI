"""Measure the prompt suite: characters, tokens, section shares and duplicate lines.

Why a tool instead of eyeballing: every prompt constant is paid on every turn, and the
audit (`docs/PROMPT_SUITE_AUDIT.md`) claims numbers. The numbers must be reproducible
from a clean checkout with one command.

Usage::

    uv run python scripts/prompt_suite_tokens.py
    uv run python scripts/prompt_suite_tokens.py --json

``tokens`` uses ``palatium_ai.core.context.tokens.count_tokens`` (the same estimator the
budget tests use), so a value here and a ceiling in a test are comparable.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys

from collections import Counter
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from palatium_ai.core.context.tokens import count_tokens  # noqa: E402

#: (module, attribute) — the prompts the assistant's answer path actually sends.
PROMPTS: tuple[tuple[str, str], ...] = (
    ("palatium_ai.application.agents.formatter.prompts", "FORMATTER_SYSTEM_PROMPT"),
    ("palatium_ai.application.agents.formatter.prompts", "FORMATTER_SCHEMA_PROMPT"),
    ("palatium_ai.application.agents.formatter.prompts", "SPOKEN_MODULE"),
    ("palatium_ai.application.agents.researcher.prompts", "RESEARCHER_SYSTEM_PROMPT"),
    ("palatium_ai.application.agents.critic.prompts", "CRITIC_SYSTEM_PROMPT"),
    ("palatium_ai.application.agents.analyst.prompts", "ANALYST_SYSTEM_PROMPT"),
    ("palatium_ai.application.agents.memory_keeper.prompts", "MEMORY_KEEPER_SYSTEM_PROMPT"),
    ("palatium_ai.application.agents.text_ingestor.prompts", "TEXT_INGESTOR_CONTEXT_PREFIX_SYSTEM_PROMPT"),
    (
        "palatium_ai.application.agents.context_enricher.continuation.prompts",
        "CONTEXTUALIZER_SYSTEM_PROMPT",
    ),
)


def _load(module: str, attribute: str) -> str:
    return str(getattr(importlib.import_module(module), attribute))


def _sections(prompt: str) -> dict[str, int]:
    """Token count per ``## `` section (preamble included), sorted by size."""
    parts = re.split(r"(?m)^## ", prompt)
    shares: dict[str, int] = {}
    for index, part in enumerate(parts):
        title = part.splitlines()[0].strip()[:48] if part.strip() else "(empty)"
        label = "(preamble)" if index == 0 else title
        shares[label] = count_tokens(part)
    return dict(sorted(shares.items(), key=lambda item: item[1], reverse=True))


def _duplicate_lines(prompts: dict[str, str]) -> list[tuple[str, int, list[str]]]:
    """Lines of 40+ chars repeated across prompts — the copy that drifts silently."""
    owners: dict[str, list[str]] = {}
    for name, prompt in prompts.items():
        for line in prompt.splitlines():
            stripped = line.strip()
            if len(stripped) >= 40 and not stripped.startswith(("#", "-", "1.", "2.")):
                owners.setdefault(stripped, []).append(name)
    return [(line, len(names), sorted(set(names))) for line, names in owners.items() if len(set(names)) > 1]


def collect() -> dict[str, Any]:
    prompts = {f"{module.rsplit('.', 1)[-1]}.{attribute}": _load(module, attribute) for module, attribute in PROMPTS}
    report: dict[str, Any] = {"prompts": {}, "duplicate_lines": []}
    for name, prompt in prompts.items():
        report["prompts"][name] = {
            "chars": len(prompt),
            "tokens": count_tokens(prompt),
            "sections": _sections(prompt),
        }
    report["duplicate_lines"] = [
        {"line": line, "prompts": names} for line, count, names in _duplicate_lines(prompts) if count > 1
    ]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args()
    report = collect()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"{'prompt':52} {'chars':>7} {'tokens':>7}")
    for name, data in report["prompts"].items():
        print(f"{name:52} {data['chars']:>7} {data['tokens']:>7}")
    print("\ntop sections:")
    for name, data in report["prompts"].items():
        top = list(data["sections"].items())[:3]
        share = ", ".join(f"{title} {tokens}" for title, tokens in top)
        print(f"- {name}: {share}")
    duplicates = Counter(entry["line"] for entry in report["duplicate_lines"])
    print(f"\nduplicate 40+ char lines across prompts: {sum(duplicates.values())}")
    for entry in report["duplicate_lines"][:10]:
        print(f"- {entry['line'][:72]!r} in {', '.join(entry['prompts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
