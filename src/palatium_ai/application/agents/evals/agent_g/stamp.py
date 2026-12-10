# src/palatium_ai/application/agents/evals/agent_g/stamp.py

"""Grader freeze for Agent G: the sha256 every G report carries.

``agent_g_eval.py`` holds both G1–G30 (dev) and G31–G50 (withheld). One module, one
recorded hash in ``docs/agent_g_grader.sha256``, checked by
``tests/unit/test_agent_g_evals.py`` and stamped into ``docs/AGENT_G_BASELINE.md``.

The freeze exists for the same reason as H's: a criterion edited after a measurement was
seen makes a before/after table untrustworthy. To change a criterion on purpose, edit the
grader, write the reason in the hash file, and update the hash in the same PR — before any
new measurement.
"""

from __future__ import annotations

from pathlib import Path

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

#: ``stamp.py`` → agent_g → evals → agents → application → palatium_ai → src → <repo>.
_PACKAGE_ROOT = Path(__file__).resolve().parents[4]
REPO_ROOT = _PACKAGE_ROOT.parents[1]

GRADER_PATH = _PACKAGE_ROOT / "domain" / "mcp" / "agent_g_eval.py"
HASH_FILE = REPO_ROOT / "docs" / "agent_g_grader.sha256"


def sha256_file(path: Path) -> str:
    """Canonical (LF-normalised) sha256: the same digest in a CRLF and an LF checkout.

    A raw-byte hash made the freeze depend on ``core.autocrlf``: the author's CRLF copy
    matched the pin while a clean LF checkout reported the same criteria as "unfrozen".
    See ``application/agents/evals/canonical_hash.py`` for the rule and its bounds.
    """
    return sha256_canonical_file(path)


def grader_sha256() -> str:
    return sha256_file(GRADER_PATH)


def recorded_sha256() -> str | None:
    """Hash recorded in ``docs/agent_g_grader.sha256`` (``None`` when absent)."""
    if not HASH_FILE.is_file():
        return None
    for line in HASH_FILE.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        token = text.split()[0]
        if len(token) == 64 and all(char in "0123456789abcdef" for char in token):
            return token
    return None


def stamp_line() -> str:
    """One markdown line for the header of a G report (``n/a`` when unrecorded)."""
    recorded = recorded_sha256()
    actual = grader_sha256() if GRADER_PATH.is_file() else "module-missing"
    try:
        doc_name = HASH_FILE.relative_to(REPO_ROOT).as_posix()
    except ValueError:  # pragma: no cover — repo layout is stable
        doc_name = HASH_FILE.name
    verdict = "frozen" if recorded == actual else "UNFROZEN (hash differs from the recorded value)"
    return f"> Grader sha256: `{actual}` (`{GRADER_PATH.name}`, {verdict} vs `{doc_name}`)."


__all__ = [
    "GRADER_PATH",
    "HASH_FILE",
    "REPO_ROOT",
    "grader_sha256",
    "recorded_sha256",
    "sha256_file",
    "stamp_line",
]
