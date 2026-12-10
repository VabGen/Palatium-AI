# src/palatium_ai/application/agents/evals/agent_h/stamp.py

"""Grader freeze: the sha256 that every H report carries.

The dev grader (``agent_h_eval.py``) and the held-out test grader
(``agent_h_test_eval.py``) are frozen before the first measurement. Their hashes live in
``docs/agent_h_grader.sha256`` / ``docs/agent_h_test_grader.sha256`` and a unit test fails
when a module drifts from its recorded hash, so a criterion cannot be edited after a run
to make the number greener. Reports stamp the hash they were produced with — a report
whose stamp differs from the recorded hash was produced by an unfrozen grader.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

#: ``stamp.py`` → agent_h → evals → agents → application → palatium_ai → src → <repo>.
_PACKAGE_ROOT = Path(__file__).resolve().parents[4]
REPO_ROOT = _PACKAGE_ROOT.parents[1]

SuiteName = Literal["dev", "test", "heldout"]

DEV_GRADER_PATH = _PACKAGE_ROOT / "domain" / "mcp" / "agent_h_eval.py"
TEST_GRADER_PATH = _PACKAGE_ROOT / "domain" / "mcp" / "agent_h_test_eval.py"
HELDOUT_GRADER_PATH = _PACKAGE_ROOT / "domain" / "mcp" / "agent_h_heldout_eval.py"

DEV_HASH_FILE = REPO_ROOT / "docs" / "agent_h_grader.sha256"
TEST_HASH_FILE = REPO_ROOT / "docs" / "agent_h_test_grader.sha256"
HELDOUT_HASH_FILE = REPO_ROOT / "docs" / "agent_h_heldout_grader.sha256"

_GRADERS: dict[SuiteName, tuple[Path, Path]] = {
    "dev": (DEV_GRADER_PATH, DEV_HASH_FILE),
    "test": (TEST_GRADER_PATH, TEST_HASH_FILE),
    "heldout": (HELDOUT_GRADER_PATH, HELDOUT_HASH_FILE),
}


def sha256_file(path: Path) -> str:
    """Canonical (LF-normalised) sha256: the same digest in a CRLF and an LF checkout.

    A raw-byte hash made the freeze depend on ``core.autocrlf``: the author's CRLF copy
    matched the pin while a clean LF checkout reported the same criteria as "unfrozen".
    """
    return sha256_canonical_file(path)


def grader_sha256(suite: SuiteName = "dev") -> str:
    """Hash of the grader module that owns this suite's criteria."""
    path, _ = _GRADERS[suite]
    return sha256_file(path)


def recorded_sha256(suite: SuiteName = "dev") -> str | None:
    """Hash recorded in ``docs/*.sha256`` (``None`` when the freeze file is absent)."""
    _, hash_file = _GRADERS[suite]
    if not hash_file.is_file():
        return None
    for line in hash_file.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        token = text.split()[0]
        if len(token) == 64 and all(char in "0123456789abcdef" for char in token):
            return token
    return None


def grader_path(suite: SuiteName = "dev") -> Path:
    return _GRADERS[suite][0]


def grader_hash_file(suite: SuiteName = "dev") -> Path:
    return _GRADERS[suite][1]


def stamp_line(suite: SuiteName = "dev") -> str:
    """One markdown line for the header of an H report (``n/a`` for an unrecorded suite)."""
    path, hash_file = _GRADERS[suite]
    recorded = recorded_sha256(suite)
    actual = grader_sha256(suite) if path.is_file() else "module-missing"
    try:
        doc_name = hash_file.relative_to(REPO_ROOT).as_posix()
    except ValueError:  # pragma: no cover — repo layout is stable
        doc_name = hash_file.name
    verdict = "frozen" if recorded == actual else "UNFROZEN (hash differs from the recorded value)"
    return f"> Grader sha256: `{actual}` (`{path.name}`, {verdict} vs `{doc_name}`)."


__all__ = [
    "DEV_GRADER_PATH",
    "DEV_HASH_FILE",
    "HELDOUT_GRADER_PATH",
    "HELDOUT_HASH_FILE",
    "REPO_ROOT",
    "TEST_GRADER_PATH",
    "TEST_HASH_FILE",
    "SuiteName",
    "grader_hash_file",
    "grader_path",
    "grader_sha256",
    "recorded_sha256",
    "sha256_file",
    "stamp_line",
]
