"""Harness hygiene: a test run must not forge entries in the audit chain (040).

The chain is append-only and tamper-evident, so a test that lets the real ``AuditChainLogger``
write is not "just noise": it leaves fabricated HITL approvals and attachment events that no
one can delete without cutting the chain. A unit run used to add several hundred such records.

The check reads the value ``tests/conftest.py`` pins before any ``palatium_ai`` import.
"""

from __future__ import annotations

import os

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]


def test_audit_log_is_redirected_outside_the_repository() -> None:
    configured = os.environ.get("AUDIT_LOG_FILE", "").strip()

    assert configured, (
        "tests/conftest.py must pin AUDIT_LOG_FILE; the default resolves to "
        "'<repo>/.cursor/logs/audit-chain.log', i.e. the real chain"
    )
    assert not Path(configured).resolve().is_relative_to(_REPO_ROOT), (
        f"AUDIT_LOG_FILE={configured!r} points into the repository: a test would forge "
        "tamper-evident audit records that cannot be removed afterwards"
    )
