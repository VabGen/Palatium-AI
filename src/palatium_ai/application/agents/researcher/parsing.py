# src/palatium_ai/application/agents/researcher/parsing.py

"""Decode Researcher AgentInput and parse LLM/MCP outputs."""

from __future__ import annotations

import json
import re

from typing import Literal

from pydantic import ValidationError

from palatium_ai.application.agents.researcher.config import SUMMARY_MAX_CHARS
from palatium_ai.application.services.evidence_measure import coerce_finding_kind
from palatium_ai.application.tools.mcp import MCPToolCallOutcome
from palatium_ai.core.logging import get_logger
from palatium_ai.core.logging.redact import redact_text
from palatium_ai.core.prompting.fences import close_marker, header_prefix
from palatium_ai.domain.agents.researcher import ResearcherFinding, ResearcherInput, ResearcherOutput
from palatium_ai.domain.llm.json_codec import LLMJSONError, loads_llm_json
from palatium_ai.domain.mcp.platform_schemas import (
    PlatformReadAttachmentOutput,
    PlatformSearchKnowledgeOutput,
)
from palatium_ai.domain.memory.tool_output import (
    compress_worker_context,
    wrap_untrusted_tool_output,
)

logger = get_logger(__name__)

FAILURE_PLACEHOLDER_SUMMARY = "(no output)"


def decode_researcher_input(input_context: dict[str, str]) -> ResearcherInput:
    import json

    from palatium_ai.domain.agents.context_packet import ContextPacket
    from palatium_ai.domain.memory.turns import DialogTurnWindow

    packet = ContextPacket.model_validate_json(input_context["context_packet_json"])
    prior = input_context.get("prior_context", "").strip()
    revision = input_context.get("revision_feedback", "").strip()
    dialog_window: DialogTurnWindow | None = None
    raw_dialog = (input_context.get("dialog_window_json") or "").strip()
    if raw_dialog:
        try:
            dialog_window = DialogTurnWindow.model_validate_json(raw_dialog)
        except Exception:  # noqa: BLE001  # malformed dialog window degrades to no window
            dialog_window = None
    memory_hints: tuple[str, ...] = ()
    raw_mh = input_context.get("memory_hints_json") or "[]"
    try:
        parsed_mh = json.loads(raw_mh)
        if isinstance(parsed_mh, list):
            memory_hints = tuple(str(h) for h in parsed_mh if str(h).strip())
    except Exception:  # noqa: BLE001  # malformed memory hints degrade to an empty tuple
        memory_hints = ()
    transformation = (input_context.get("transformation") or "none").strip() or "none"
    refers_to_prior = (input_context.get("refers_to_prior") or "false").strip().lower() == "true"
    raw_user_text = (input_context.get("raw_user_text") or "").strip()
    return ResearcherInput(
        task_id=input_context["_task_id"],
        context_packet=packet,
        prior_context=prior or None,
        mcp_tool_output_max_chars=int(input_context.get("mcp_tool_output_max_chars", "3000")),
        revision_feedback=revision or None,
        dialog_window=dialog_window,
        memory_hints=memory_hints,
        transformation=transformation,
        refers_to_prior=refers_to_prior,
        raw_user_text=raw_user_text,
    )


def parse_researcher_output(raw_content: str) -> ResearcherOutput:
    """Parse LLM JSON into ResearcherOutput with hardening against malformed values.

    Freeform / non-object payloads (a reason_only text task whose model answers prose
    even under a strict schema) degrade to a summary envelope instead of
    killing the turn with ``Researcher JSON must be an object`` (030.8).

    When the codec fails but the text is still a worker envelope, lift
    ``summary`` structurally (2026 JSON-bleed) — never ship the wire format.
    """
    from palatium_ai.domain.policies.worker_prose import WorkerProsePolicy

    text = (raw_content or "").strip()
    if not text:
        raise ValueError("Researcher output empty")

    try:
        payload = loads_llm_json(text)
    except LLMJSONError:
        lifted = WorkerProsePolicy.lift_summary_envelope(text)
        if lifted is not None:
            return _envelope_recovered_output(lifted)
        return _freeform_researcher_output(text)

    if isinstance(payload, str):
        lifted = WorkerProsePolicy.lift_summary_envelope(payload.strip() or text)
        if lifted is not None:
            return _envelope_recovered_output(lifted)
        return _freeform_researcher_output(payload.strip() or text)
    if not isinstance(payload, dict):
        return _freeform_researcher_output(text)

    raw_summary = payload.get("summary", "No summary provided")
    summary = WorkerProsePolicy.user_visible(str(raw_summary).strip() or "No summary provided")
    if len(summary) > SUMMARY_MAX_CHARS:
        summary = summary[:SUMMARY_MAX_CHARS].rstrip() + "…"

    try:
        confidence = float(payload.get("confidence", 0.0))
    except TypeError, ValueError:
        confidence = 0.0
    if confidence != confidence or confidence in (float("inf"), float("-inf")):
        confidence = 0.0
    confidence = min(max(confidence, 0.0), 1.0)

    raw_sources = payload.get("sources_used", [])
    sources = tuple(str(item) for item in raw_sources)[:10] if isinstance(raw_sources, list) else ()

    return ResearcherOutput(
        summary=summary,
        confidence=confidence,
        sources_used=sources,
        findings=_parse_findings(payload.get("findings")),
    )


#: One answer cannot propose more claims than this; the cap is a budget, not a judgement.
_MAX_PARSED_FINDINGS = 40


def _parse_findings(raw: object) -> tuple[ResearcherFinding, ...]:
    """Salvage well-formed claims from the model payload, drop the rest (030.8).

    A malformed entry is *skipped*, not repaired: inventing a quote on the model's behalf is the
    hallucination this whole path exists to catch. Verification against the source text happens
    later (``evidence_measure``) — the parser has no text and must not pretend to check.
    """
    if not isinstance(raw, list):
        return ()
    findings: list[ResearcherFinding] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        claim = item.get("claim")
        quote = item.get("quote")
        if not isinstance(claim, str) or not isinstance(quote, str):
            continue
        try:
            findings.append(
                ResearcherFinding(
                    claim=claim.strip(),
                    quote=quote.strip(),
                    kind=coerce_finding_kind(item.get("kind")),
                )
            )
        except ValueError:
            continue
        if len(findings) >= _MAX_PARSED_FINDINGS:
            break
    return tuple(findings)


_ENVELOPE_RECOVERED_CONFIDENCE = 0.7


def _envelope_recovered_output(summary: str) -> ResearcherOutput:
    """Envelope recovered after codec failure — prose only, soft confidence."""
    text = summary.strip() or "No summary provided"
    if len(text) > SUMMARY_MAX_CHARS:
        text = text[:SUMMARY_MAX_CHARS].rstrip() + "…"
    return ResearcherOutput(
        summary=text,
        confidence=_ENVELOPE_RECOVERED_CONFIDENCE,
        sources_used=("envelope_recovered",),
    )


# Soft confidence when the model returned prose instead of the JSON envelope (030.4).
_FREEFORM_CONFIDENCE_FLOOR = 0.40
_FREEFORM_CONFIDENCE_CEILING = 0.75
_FREEFORM_CONFIDENCE_CHARS_FULL = 500


def _freeform_researcher_output(text: str) -> ResearcherOutput:
    """Wrap non-object LLM text as a Researcher summary (reason_only resilience)."""
    from palatium_ai.domain.policies.worker_prose import WorkerProsePolicy

    # Last chance: broken envelope still carrying a summary string field.
    lifted = WorkerProsePolicy.lift_summary_envelope(text)
    if lifted is not None:
        return _envelope_recovered_output(lifted)
    summary = _unwrap_json_string(text.strip()) or "No summary provided"
    # Never paint a JSON object body as freeform prose (JSON-bleed class).
    if summary.lstrip().startswith("{") and '"summary"' in summary[:200].lower():
        recovered = WorkerProsePolicy.lift_summary_envelope(summary)
        if recovered is not None:
            return _envelope_recovered_output(recovered)
    if len(summary) > SUMMARY_MAX_CHARS:
        summary = summary[:SUMMARY_MAX_CHARS].rstrip() + "…"
    ratio = min(1.0, len(summary) / float(_FREEFORM_CONFIDENCE_CHARS_FULL))
    confidence = round(
        _FREEFORM_CONFIDENCE_FLOOR + (_FREEFORM_CONFIDENCE_CEILING - _FREEFORM_CONFIDENCE_FLOOR) * ratio,
        3,
    )
    return ResearcherOutput(
        summary=summary,
        confidence=confidence,
        sources_used=("llm_freeform",),
    )


def _unwrap_json_string(text: str) -> str:
    """Decode a top-level JSON string when the object codec rejected it."""
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(loaded, str) and loaded.strip():
            return loaded.strip()
    return text


def approval_granted(decision: object) -> bool:
    """Interpret LangGraph resume payload from HITL approve/reject."""
    if isinstance(decision, dict):
        action = decision.get("action_id") or decision.get("action")
        return action in {"approve", "approved", "allow"}
    if isinstance(decision, str):
        return decision.strip().lower() in {"approve", "approved", "allow"}
    return False


def redact_mcp_arguments(arguments: dict[str, object]) -> dict[str, object]:
    """Redact secret-shaped substrings before checkpoint/HITL interrupt payload."""
    redacted: dict[str, object] = {}
    for key, value in arguments.items():
        if isinstance(value, str):
            redacted[key] = redact_text(value)
        else:
            redacted[key] = value
    return redacted


def mcp_joined_text(outcome: MCPToolCallOutcome) -> str:
    """Join MCP text parts and redact secrets. Empty when the tool sent no text."""
    parts: list[str] = []
    for item in outcome.content:
        text = item.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return redact_text("\n".join(parts))


def merge_attachment_read_outcomes(outcomes: tuple[MCPToolCallOutcome, ...]) -> MCPToolCallOutcome:
    """Fold several ``read_attachment`` payloads into one evidence body.

    Each read returns a JSON envelope whose ``fenced_text`` is that file's own
    untrusted fence. Concatenating the envelopes would nest JSON inside the prompt,
    so only the fences are kept: the synthesis step must see N documents, each
    attributed to its own file. A payload that is not the expected envelope is passed
    through unchanged rather than dropped (a lossy merge would hide a file).
    """
    blocks: list[str] = []
    for outcome in outcomes:
        for item in outcome.content:
            text = item.get("text")
            if not isinstance(text, str) or not text:
                continue
            blocks.append(_attachment_fence(text))
    return MCPToolCallOutcome(content=[{"type": "text", "text": "\n".join(blocks)}])


def _attachment_fence(raw: str) -> str:
    """Extract ``fenced_text`` from a read_attachment envelope, else keep ``raw``."""
    parsed = parse_read_attachment_output(raw)
    if parsed is not None:
        return parsed.fenced_text or raw
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    fence = payload.get("fenced_text") if isinstance(payload, dict) else None
    return fence if isinstance(fence, str) and fence else raw


def parse_read_attachment_output(raw: str) -> PlatformReadAttachmentOutput | None:
    """Validate ``read_attachment`` JSON against the frozen output envelope (070)."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    try:
        return PlatformReadAttachmentOutput.model_validate(payload)
    except ValidationError as exc:
        # A payload that announces the frozen envelope but no longer validates is contract drift.
        # Degrading quietly here is how I1 measurement vanished for a whole release: every live
        # read carried ``"ocr_engine": null``, validation failed, no attachment id was lifted and
        # 155/155 successes were logged "unmeasured" (H0 audit T7). Field locations only — values
        # may hold document text (040/060).
        invalid_fields = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
        logger.warning(
            "read_attachment.envelope_invalid",
            fields=invalid_fields,
            error_count=exc.error_count(),
        )
        return None
    except Exception:  # noqa: BLE001  # malformed tool JSON degrades to raw fence path
        return None


def unwrap_read_attachment_text(raw: str) -> str:
    """User-visible body from a singular ``read_attachment`` MCP payload.

    Plural reads already go through :func:`merge_attachment_read_outcomes`. Singular
    turns must unwrap the JSON envelope the same way — otherwise verbatim /
    Formatter passthrough ships ``{"tool":"read_attachment",...}`` to the user
    (W10.2 att_unique_name).
    """
    from palatium_ai.domain.memory.tool_output import strip_untrusted_tool_output

    fence = _attachment_fence(raw)
    return strip_untrusted_tool_output(_strip_attachment_markers(fence)).strip()


_ATTACHMENT_OPEN = re.compile(re.escape(header_prefix("attachment")) + r"[^\n>]*>>>\s*", re.MULTILINE)
_ATTACHMENT_CLOSE = re.compile(r"\s*" + re.escape(close_marker("attachment")), re.MULTILINE)


def _strip_attachment_markers(text: str) -> str:
    """Drop ``<<<ATTACHMENT:…>>>`` / ``<<<END_ATTACHMENT>>>`` for user-facing copy."""
    if not text:
        return text
    stripped = _ATTACHMENT_OPEN.sub("", text)
    stripped = _ATTACHMENT_CLOSE.sub("", stripped)
    return stripped.strip()


def mcp_payload_is_empty(raw: str) -> bool:
    """True when the tool sent no text or a search envelope with zero hits.

    Emptiness is a *search* contract: only a payload that actually carries
    ``hit_count`` and/or ``hits`` may be read as "nothing found". Other tool
    envelopes (``graph_query`` rows, attachment bodies, web results) must not be
    forced through ``PlatformSearchKnowledgeOutput`` — its ``hit_count=0`` default
    would silently drop evidence (055).

    Platform knowledge uses ``hit_count``; EDMS search uses ``hits`` + ``total``/
    ``returned`` without ``hit_count``. When ``hit_count`` is absent, emptiness is
    ``len(hits) == 0`` — never the platform model's default (W6 live path).
    """
    text = raw.strip()
    if not text:
        return True
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return False
    if not isinstance(payload, dict):
        return False
    if "hit_count" in payload:
        try:
            typed = PlatformSearchKnowledgeOutput.model_validate(payload)
        except Exception:  # noqa: BLE001  # malformed search envelope is not evidence
            return False
        return typed.hit_count == 0
    if "hits" in payload:
        hits = payload.get("hits")
        return isinstance(hits, list) and len(hits) == 0
    return False


def mcp_payload_empty_kind(raw: str) -> Literal["no_hits", "empty_corpus"] | None:
    """Classify an empty search envelope: nothing matched, or nothing is loaded.

    ``None`` when the payload is not empty (and therefore not a question about the corpus).
    The two empty states need different words to the user: a miss is "rephrase / attach a
    file", an empty corpus is "there is nothing here yet". The flag is a boolean by
    construction — the handler never sends a count of the scope, so this classifier cannot
    accidentally learn one.
    """
    if not mcp_payload_is_empty(raw):
        return None
    try:
        payload = json.loads(raw.strip())
    except json.JSONDecodeError:
        return "no_hits"
    if not isinstance(payload, dict):
        return "no_hits"
    if "hit_count" in payload:
        try:
            typed = PlatformSearchKnowledgeOutput.model_validate(payload)
        except Exception:  # noqa: BLE001  # unparseable envelope degrades to the plain miss
            return "no_hits"
        return "empty_corpus" if typed.corpus_documents is False else "no_hits"
    # EDMS / hits-only search envelopes have no corpus probe.
    return "no_hits"


def summarize_mcp_content(
    outcome: MCPToolCallOutcome,
    *,
    max_chars: int,
    server_name: str,
    tool_name: str,
) -> str:
    """Convert MCP tool content into budgeted untrusted text for downstream LLM."""
    raw = mcp_joined_text(outcome) or "MCP tool returned no text content."
    fenced = wrap_untrusted_tool_output(raw, source=f"mcp:{server_name}.{tool_name}")
    return compress_worker_context(fenced, max_chars=max_chars, label="mcp")


# Soft saturation for MCP evidence length → confidence (030.4 deterministic grader).
_MCP_CONFIDENCE_EMPTY = 0.15
_MCP_CONFIDENCE_FLOOR = 0.40
_MCP_CONFIDENCE_CEILING = 0.85
_MCP_CONFIDENCE_CHARS_FULL = 500


def score_mcp_tool_confidence(*, is_error: bool, summary_chars: int) -> float:
    """Deterministic confidence from MCP outcome signals (no hardcoded 0.65/0.2).

    Error → 0.0. Empty usable text → low partial. Longer evidence saturates toward
    ``_MCP_CONFIDENCE_CEILING`` so thin results stay below a typical 0.7 threshold.
    """
    if is_error:
        return 0.0
    usable = max(0, summary_chars)
    if usable <= 0:
        return _MCP_CONFIDENCE_EMPTY
    ratio = min(1.0, usable / float(_MCP_CONFIDENCE_CHARS_FULL))
    return round(_MCP_CONFIDENCE_FLOOR + (_MCP_CONFIDENCE_CEILING - _MCP_CONFIDENCE_FLOOR) * ratio, 3)
