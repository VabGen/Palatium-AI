"""Machine codes the EDMS adapter returns, and the user copy they owe (owner 2026-12-08).

The adapter and the host auth router both emit ``sed_*`` codes. Two of them are printed
today next to an English sentence (``{"error": true, "code": "sed_token_missing",
"message": "SED bearer missing or expired", "hint": "Re-authenticate in the widget…"}``).
The model sees that sentence as tool output and can quote it; the user then reads an
implementation message in their answer. The rule is therefore structural, not stylistic:

* a typed tool error travels as **the code only** — the message/hint are dropped at the
  one place tool text enters the model (``application/tools/mcp.py``), and detection reads
  the adapter's ``code`` under its ``error: true`` marker (or the normalized
  ``{"error": "<code>"}`` envelope);
* the answer for a code is **catalog copy** (``locales/*.ftl``), resolved like
  ``mcp_tool_error``, so it follows the turn's locale instead of a literal in code;
* every code below has copy, and a test scans the adapter for new ``sed_*`` codes so a
  code added there cannot ship without a phrase.

The mapping is a *reason → catalog key* dictionary, not a phrase list: nothing here reads
the answer wording.
"""

from __future__ import annotations

import json

from collections.abc import Mapping
from typing import Literal, cast

#: Codes that mean "the SED authorization is missing or no longer valid". These are the
#: ones the widget can fix by re-exchanging the host token, so they also drive the
#: ``auth_required`` SSE frame (owner step 1.8).
SED_AUTH_CODES = frozenset({"sed_token_missing", "sed_unauthorized"})

#: Adapter code → catalog key. ``sed_circuit_open``/``sed_timeout``/``sed_unreachable``/
#: ``sed_http_error`` are one user statement ("модуль недоступен"), but the codes stay
#: distinct in traces and metrics. The write codes carry the fail-closed rule: a write may
#: have landed, so the copy says "check the card" instead of "not done".
SED_ANSWER_COPY: Mapping[str, str] = {
    "sed_token_missing": "sed_auth_required",
    "sed_unauthorized": "sed_auth_required",
    "sed_forbidden": "sed_forbidden",
    "sed_not_found": "sed_not_found",
    "sed_request_invalid": "sed_request_invalid",
    "sed_circuit_open": "sed_unavailable",
    "sed_timeout": "sed_unavailable",
    "sed_unreachable": "sed_unavailable",
    "sed_http_error": "sed_unavailable",
    "sed_process_bad_body": "sed_unavailable",
    "sed_write_not_ok": "sed_write_failed",
    "sed_write_bad_body": "sed_write_unconfirmed",
    "sed_write_missing_id": "sed_write_unconfirmed",
}

SedToolErrorCode = Literal[
    "sed_token_missing",
    "sed_unauthorized",
    "sed_forbidden",
    "sed_not_found",
    "sed_request_invalid",
    "sed_circuit_open",
    "sed_timeout",
    "sed_unreachable",
    "sed_http_error",
    "sed_process_bad_body",
    "sed_write_not_ok",
    "sed_write_bad_body",
    "sed_write_missing_id",
]


def is_sed_code(code: object) -> bool:
    return isinstance(code, str) and code in SED_ANSWER_COPY


def as_sed_code(code: object) -> SedToolErrorCode | None:
    """The code narrowed to the closed set, or ``None`` when it is not one of ours."""
    if not isinstance(code, str) or code not in SED_ANSWER_COPY:
        return None
    return cast("SedToolErrorCode", code)


def sed_answer_key(code: object) -> str | None:
    """Catalog key for a code, or ``None`` when the code is not ours."""
    return SED_ANSWER_COPY.get(code) if isinstance(code, str) else None


def typed_tool_error(text: str) -> SedToolErrorCode | None:
    """The ``sed_*`` code carried by a tool payload, if the payload is one.

    FastMCP reports these as a **successful** result whose body is a JSON object with
    ``error``; that is why ``result.is_error`` alone is not enough to notice them.

    Two envelopes are read, both fail-closed to the closed ``sed_*`` set:

    * adapter: ``{"error": true, "code": "sed_token_missing", ...}`` — the boolean marks
      a failure and ``code`` names the reason;
    * normalized: ``{"error": "sed_token_missing"}`` — what the Host emits after
      detection (and what a hand-built envelope may carry).

    A string ``error`` always wins; ``code`` is consulted only under the boolean marker,
    so a successful DTO that happens to have a ``code`` field is never misread.
    """
    raw = text.strip()
    if not raw.startswith("{"):
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, Mapping):
        return None
    error = payload.get("error")
    if isinstance(error, str):
        return as_sed_code(error)
    if error is True:
        return as_sed_code(payload.get("code"))
    return None
