# src/palatium_ai/presentation/api/refusal_reasons.py

"""Closed vocabulary of machine reasons the API may return as ``detail`` (F28/F29).

An HTTP refusal has two parts with two different owners:

* the **status** — a fact, decided by the exception *type* (``403`` for a scope denial,
  ``402`` for an exhausted budget), never by English words in the message;
* the **body** — a token from this list. The sentence a person reads lives in the web
  catalog (``web/src/lib/serverReasons.ts`` → ``i18n/messages.ts``), because the UI locale
  is the client's business and the server's prose is the operator's.

Before this module the body was ``str(exc)``, so a turn could be answered with
``attachment not found: 3f2a…`` (a UUID), ``Daily cost budget exceeded for 'acme-org':
spent=0.4213 budget=0.2`` (a tenant key and internal numbers) or
``Platform kill switch is engaged`` — English infrastructure text where the answer goes.

Why one module and not one constant per router: the client map is a *closed* set, and a
token added on one side without the other is a person staring at ``attachment_not_usable``.
``tests/contract/test_refusal_reason_parity.py`` compares this list with the TypeScript map
in both directions, so an addition on either side fails until both exist.
"""

from __future__ import annotations

from typing import Final

from palatium_ai.domain.policies.memory_namespace import MEMORY_SCOPE_DENIED
from palatium_ai.domain.policies.turn_input import EMPTY_TURN_TEXT, LONG_ASK_NEEDS_ATTACHMENT

# ── Turn path (intents router): the refusal is drawn in the assistant's bubble ────
#: The platform kill switch stopped the turn; the answer is not composed (503).
TURN_BLOCKED_BY_KILL_SWITCH: Final = "turn_blocked_by_kill_switch"
#: A turn/daily cost budget refused the request (402) — numbers stay in the log.
TURN_COST_BUDGET_EXCEEDED: Final = "turn_cost_budget_exceeded"
#: The caller does not own the thread they addressed (403).
SESSION_ACCESS_DENIED: Final = "session_access_denied"

# ── Attachments referenced by a turn ────────────────────────────────────────────
#: The id is not visible to the caller (404); the UUID itself is not echoed.
ATTACHMENT_NOT_FOUND: Final = "attachment_not_found"
#: The row exists but is not ``ready``/``indexed`` (409); the internal state stays out.
ATTACHMENT_NOT_USABLE: Final = "attachment_not_usable"
#: ``attach``-mode intake without a dialog thread (422).
ATTACHMENT_THREAD_REQUIRED: Final = "attachment_thread_required"
#: Any other intake/use-case refusal (400).
ATTACHMENT_REFUSED: Final = "attachment_refused"

# ── Memory layer (F28) ──────────────────────────────────────────────────────────
#: The memory stage was not wired into this deployment (503).
MEMORY_UNAVAILABLE: Final = "memory_unavailable"
#: W11 isolation: the thread's last turn set ``use_memory=false`` (409).
MEMORY_DISABLED_FOR_SESSION: Final = "memory_disabled_for_session"
#: A stage rejected the payload — kind/type/entry_key (400).
MEMORY_REQUEST_INVALID: Final = "memory_request_invalid"
#: ``SecretScanError`` refused the text (400); the scanner's field name is not shown.
MEMORY_TEXT_SECRET_DETECTED: Final = "memory_text_secret_detected"  # noqa: S105 — machine reason code, not a credential

# ── Code execute (ADR 0029) ─────────────────────────────────────────────────────
#: Kill-switch / org flag off (403).
CODE_EXECUTE_DISABLED: Final = "code_execute_disabled"
#: Service not wired (503).
CODE_EXECUTE_UNAVAILABLE: Final = "code_execute_unavailable"
#: Invalid payload / ownership / size (400).
CODE_EXECUTE_REQUEST_INVALID: Final = "code_execute_request_invalid"
#: Deployment enforces MFA step-up for high-risk approve (409): the client falls back
#: to the approval card, because step-up is re-authentication, not a redundant click.
CODE_EXECUTE_STEP_UP_REQUIRED: Final = "code_execute_step_up_required"

#: Every reason the API may answer with. The client must translate each one; a code
#: outside this set is a bug on the server side, not an untranslated line.
REFUSAL_REASONS: Final[frozenset[str]] = frozenset(
    {
        EMPTY_TURN_TEXT,
        LONG_ASK_NEEDS_ATTACHMENT,
        TURN_BLOCKED_BY_KILL_SWITCH,
        TURN_COST_BUDGET_EXCEEDED,
        SESSION_ACCESS_DENIED,
        ATTACHMENT_NOT_FOUND,
        ATTACHMENT_NOT_USABLE,
        ATTACHMENT_THREAD_REQUIRED,
        ATTACHMENT_REFUSED,
        MEMORY_UNAVAILABLE,
        MEMORY_DISABLED_FOR_SESSION,
        MEMORY_REQUEST_INVALID,
        MEMORY_TEXT_SECRET_DETECTED,
        MEMORY_SCOPE_DENIED,
        CODE_EXECUTE_DISABLED,
        CODE_EXECUTE_UNAVAILABLE,
        CODE_EXECUTE_REQUEST_INVALID,
        CODE_EXECUTE_STEP_UP_REQUIRED,
    }
)


__all__ = [
    "ATTACHMENT_NOT_FOUND",
    "ATTACHMENT_NOT_USABLE",
    "ATTACHMENT_REFUSED",
    "ATTACHMENT_THREAD_REQUIRED",
    "CODE_EXECUTE_DISABLED",
    "CODE_EXECUTE_REQUEST_INVALID",
    "CODE_EXECUTE_STEP_UP_REQUIRED",
    "CODE_EXECUTE_UNAVAILABLE",
    "MEMORY_DISABLED_FOR_SESSION",
    "MEMORY_REQUEST_INVALID",
    "MEMORY_TEXT_SECRET_DETECTED",
    "MEMORY_UNAVAILABLE",
    "REFUSAL_REASONS",
    "SESSION_ACCESS_DENIED",
    "TURN_BLOCKED_BY_KILL_SWITCH",
    "TURN_COST_BUDGET_EXCEEDED",
]
