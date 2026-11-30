"""I6 — ``grounding="required"`` makes rehydration mandatory.

Spec: ``docs/specs/SPEC-002.md`` §1/§2. The production defect was an explicit branch that
*skipped* re-reading the attachment exactly when grounding required it
(``rehydrate_reason=grounding_required_skip_rehydrate``, 18/18 turns), so the model answered
about a document it had never been given.
"""

from __future__ import annotations

import inspect

from typing import Any
from uuid import uuid4

from tests.support.invariants import read_source, relative, require_module, source_files

_SPEC = "SPEC-002 §2"
_SKIP_BRANCH = "grounding_required_skip_rehydrate"


def test_required_grounding_has_no_skip_branch() -> None:
    """The inverse branch must not exist anywhere: not disabled, not behind a flag."""
    offenders = [relative(path) for path in source_files() if _SKIP_BRANCH in read_source(path)]
    assert not offenders, (
        f"I6: {_SKIP_BRANCH!r} still present in {offenders}; grounding=required must rehydrate "
        "the attachment, and the recorded reason must say why it did"
    )


def test_the_rehydrate_decision_has_no_grounding_axis() -> None:
    """The deleted branch keyed on ``grounding``; the scan above catches the old *name*.

    This catches the axis coming back under a different name — which is how the skip was
    expressible in the first place: once the decision can see ``grounding``, "required and
    already fenced" becomes a writable condition again (and the last time it was written,
    18/18 turns skipped the re-read). The policy decides *whether the dialog turn still
    binds the upload*; the grounding mode belongs to the caller (I6, SPEC-002 §4).
    """
    module: Any = require_module(
        "palatium_ai.domain.policies.attachment_stickiness", symbol="AttachmentStickinessPolicy", spec=_SPEC
    )
    parameters = inspect.signature(module.AttachmentStickinessPolicy.decide_rehydrate).parameters
    assert "grounding" not in parameters, (
        "I6: grounding is not an input of the rehydrate decision — a branch that sees it can "
        "skip the re-read exactly on the turn that needs it"
    )


def test_turn_state_carries_resolved_attachments() -> None:
    state: Any = require_module("palatium_ai.domain.turn.state", symbol="TurnState", spec=_SPEC)
    attachment_id = uuid4()
    empty = state.TurnState(thread_id="thread-1", policy_version="1")
    assert empty.resolved_attachments == ()
    resolved = state.TurnState(thread_id="thread-1", policy_version="1", resolved_attachments=(attachment_id,))
    assert resolved.resolved_attachments == (attachment_id,)
