"""I11 — the writer of a document task is the worker; the formatter only renders.

Spec: ``docs/specs/SPEC-004.md`` §4. A formatter that can call tools or look at facts can
introduce claims nobody verified, which defeats the point of separating rendering from
writing. Two checks: the shipped formatter has no tools, and the shipped policy table passes
the fail-fast validation that encodes I2/I11 (``grounding=required ⇒ writer=worker``).
"""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
from tests.support.invariants import REPO_ROOT, require_module

_SPEC = "SPEC-004 §4"
_POLICY = "palatium_ai.application.orchestration.policy"
_POLICY_FILE = REPO_ROOT / "src" / "palatium_ai" / "application" / "orchestration" / "policy.yaml"


def test_formatter_has_no_tools() -> None:
    assert FORMATTER_CONFIG.allowed_tools == (), "I11: the formatter renders; any tool in its allow-list is a second writer"
    assert FORMATTER_CONFIG.role == "formatter"


def test_shipped_policy_passes_fail_fast_validation() -> None:
    """A table that violates I2/I11 must not load — otherwise the invariant is advisory."""
    policy: Any = require_module(_POLICY, symbol="validate_policy", spec=_SPEC)
    table = policy.load_policy(_POLICY_FILE)
    policy.validate_policy(table)


def test_the_validator_actually_rejects_a_broken_table() -> None:
    """A passing shipped table alone does not prove the validator runs (I12 mutation audit).

    ``validate_policy`` returning ``None`` unconditionally would leave the shipped table
    green — the row would be decoration. So the invariant module owns one negative case:
    the same table with an evidence row painted by the formatter must be refused. The
    failure mode is the one I11 bans, not a synthetic shape nobody would write.
    """
    policy: Any = require_module(_POLICY, symbol="validate_policy", spec=_SPEC)
    raw: Any = yaml.safe_load(_POLICY_FILE.read_text(encoding="utf-8"))
    raw["intents"]["knowledge_request"]["writer"] = "formatter"

    table = policy.PolicyTable.model_validate(raw)
    with pytest.raises(policy.PolicyViolationError, match="I11"):
        policy.validate_policy(table)
