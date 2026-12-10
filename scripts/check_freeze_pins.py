#!/usr/bin/env python3
# scripts/check_freeze_pins.py

"""Verify every ``docs/*.sha256`` freeze pin and print ``mismatches`` / ``missing``.

Two pin shapes exist in this repository, and the checker must know both — otherwise a
canonical-JSON pin is reported as a missing *file* and the report looks like a broken
freeze when nothing changed:

* ``<hash>  <path>`` — a file whose canonical sha256 (``CRLF`` → ``LF``) equals the pin;
* ``<hash>  <label>`` — a label with no path separators names a computed payload, not a
  file. Today the only one is ``agent_s_grader`` (``agent_s_eval.grader_sha256()``: the
  canonical JSON of the frozen cases, which never exists on disk as one file).

A label that is neither a known computed payload nor a file is reported as ``missing``,
never skipped: a silent skip would turn an unknown pin into a green report.

    uv run python scripts/check_freeze_pins.py
"""

from __future__ import annotations

import argparse
import re
import sys

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file  # noqa: E402

_PIN_LINE = re.compile(r"^(?P<hash>[0-9a-f]{64})\s{2}(?P<target>\S+)$")


def _computed_payloads() -> dict[str, Callable[[], str]]:
    """Labels pinned to a computed payload instead of a file on disk."""
    from palatium_ai.domain.mcp.agent_s_eval import grader_sha256

    return {"agent_s_grader": grader_sha256}


@dataclass(frozen=True, slots=True)
class Pin:
    freeze: str
    recorded: str
    target: str


@dataclass(frozen=True, slots=True)
class PinResult:
    pin: Pin
    state: str  # "ok" | "mismatch" | "missing"
    actual: str | None = None


def read_pins(docs_dir: Path = _REPO_ROOT / "docs") -> tuple[Pin, ...]:
    pins: list[Pin] = []
    for freeze in sorted(docs_dir.glob("*.sha256")):
        for line in freeze.read_text(encoding="utf-8").splitlines():
            match = _PIN_LINE.match(line.strip())
            if match is not None:
                pins.append(Pin(freeze=freeze.name, recorded=match.group("hash"), target=match.group("target")))
    return tuple(pins)


def check_pin(pin: Pin, computed: dict[str, Callable[[], str]]) -> PinResult:
    if "/" in pin.target or "\\" in pin.target:
        path = _REPO_ROOT / pin.target
        if not path.is_file():
            return PinResult(pin=pin, state="missing")
        actual = sha256_canonical_file(path)
    elif pin.target in computed:
        actual = computed[pin.target]()
    else:
        # A label that is not a known computed payload cannot be resolved: missing.
        return PinResult(pin=pin, state="missing")
    return PinResult(pin=pin, state="ok" if actual == pin.recorded else "mismatch", actual=actual)


def iter_results(docs_dir: Path = _REPO_ROOT / "docs") -> Iterator[PinResult]:
    computed = _computed_payloads()
    for pin in read_pins(docs_dir):
        yield check_pin(pin, computed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--docs-dir", type=Path, default=_REPO_ROOT / "docs")
    args = parser.parse_args(argv)

    results = list(iter_results(args.docs_dir))
    for result in results:
        detail = f" actual={result.actual}" if result.actual is not None else ""
        print(f"{result.state:<8} {result.pin.freeze}  {result.pin.target}{detail}")

    mismatches = sum(1 for result in results if result.state == "mismatch")
    missing = sum(1 for result in results if result.state == "missing")
    print(f"pins={len(results)} mismatches={mismatches} missing={missing}")
    return 0 if mismatches == 0 and missing == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
