"""Helpers for the contract-first invariant suite (``tests/invariants``, rules 000/075/077).

The invariant tests are written before the contracts they assert. That order is deliberate:
the test is the specification an implementer codes against. The failure mode this module
removes is the boring one — a test that dies with an ``ImportError`` traceback through
``importlib`` tells a junior nothing about *what* is missing or *where* it is written down.
``require_module`` turns that into a one-line, spec-pointing failure.
"""

from __future__ import annotations

import importlib

from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
INVARIANTS_DIR = REPO_ROOT / "tests" / "invariants"


def require_module(dotted: str, *, symbol: str, spec: str) -> ModuleType:
    """Import the module ``spec`` promises, or fail with a pointer to that spec.

    ``ModuleNotFoundError`` is re-raised when it comes from *inside* an existing module
    (a broken import chain is a real bug, not a missing contract).
    """
    try:
        module = importlib.import_module(dotted)
    except ModuleNotFoundError as exc:
        missing = exc.name or dotted
        if missing == dotted or dotted.startswith(f"{missing}."):
            pytest.fail(
                f"{spec}: {dotted} is not implemented yet (import stops at {missing!r}). "
                "This test is the contract — implement it, do not edit the test (I12).",
                pytrace=False,
            )
        raise
    if not hasattr(module, symbol):
        pytest.fail(
            f"{spec}: {dotted}.{symbol} is not implemented yet. "
            "This test is the contract — implement it, do not edit the test (I12).",
            pytrace=False,
        )
    return module


def source_files(relative: str = "palatium_ai") -> list[Path]:
    """Every ``*.py`` under ``src/<relative>``, sorted so failure order is stable."""
    return sorted((SRC_ROOT / relative).rglob("*.py"))


def read_source(path: Path) -> str:
    """Source text with universal newlines (a Windows checkout must not change a match)."""
    return path.read_text(encoding="utf-8", errors="replace")


def relative(path: Path) -> str:
    """Repo-relative POSIX path, for failure messages that are readable in CI logs."""
    return path.relative_to(REPO_ROOT).as_posix()
