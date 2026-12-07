# scripts/generate_agent_h_fixtures.py

"""Regenerate the synthetic ``.docx`` sources for an H suite.

Usage::

    uv run python scripts/generate_agent_h_fixtures.py [--suite dev|test] [--force] [--verify]

``--verify`` parses every document with the production ``DocxParser`` and prints the
per-case parse coverage, so a footer-only requisite is visible before grading.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from palatium_ai.application.agents.evals.agent_h.suite import HSuite, suite_by_name


async def _verify(suite: HSuite) -> int:
    failures = 0
    for case in suite.cases:
        parsed: list[str] = []
        unreadable = ""
        for key in case.doc_keys:
            try:
                parsed.append(await suite.load_doc_text(key))
            except Exception as exc:  # noqa: BLE001 — corrupt fixtures are expected here
                unreadable = f"{type(exc).__name__}: {exc}"
        gaps = suite.parse_gaps(case, parsed)
        total = sum(len(text) for text in parsed)
        flag = "PARSE-GAP" if gaps else "ok"
        suffix = f" unreadable={unreadable}" if unreadable else ""
        print(f"{case.case_id:>4} chars={total:<7} {flag} gaps={list(gaps)}{suffix}")
        if gaps:
            failures += 1
    return 0 if failures == 0 else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("dev", "test"), default="dev")
    parser.add_argument("--force", action="store_true", help="rewrite existing fixtures")
    parser.add_argument("--verify", action="store_true", help="parse and report coverage")
    args = parser.parse_args(argv)
    suite = suite_by_name(args.suite)

    written = suite.materialise(force=args.force)
    print(f"wrote {len(written)} documents to {suite.docs_dir}")
    for spec in suite.docs.values():
        print(f"  {spec.key:<20} {spec.filename}")
    if args.verify:
        print("--- parse coverage (DocxParser) ---")
        code = asyncio.run(_verify(suite))
        for case in suite.cases:
            if case.doc_keys:
                raw_len = len(suite.source_text(case))
                print(f"{case.case_id:>4} raw_source_chars={raw_len}")
        return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
