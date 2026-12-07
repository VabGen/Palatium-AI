# src/palatium_ai/domain/policies/researcher_observation.py

"""When Researcher must JIT-re-read truncated attachment evidence (055, 065).

Anthropic context engineering 2026: do not dump larger fences into the prompt —
keep the budgeted fence and load missing spans through ``platform.read_attachment``.
Pure policy: no I/O, no LLM.

P3: ``max_tool_hops`` comes from ``policy.yaml`` per intent (default 4); EDMS
search→get_document hydrates only on detail asks / single hit (never invent ids).
"""

from __future__ import annotations

import json
import re

from typing import Final

#: Fallback ceiling when policy.yaml has no ``max_tool_hops`` for the intent (P3 default 4).
MAX_TOOL_HOPS: Final[int] = 4

#: Search tools whose single hit must be hydrated before a detailed answer (playbook).
_EDMS_HYDRATE_FROM: Final[frozenset[str]] = frozenset(
    {
        "search_employees",
        "list_department_employees",
        "search_documents",
    }
)

_EDMS_HYDRATE_TO: Final[dict[str, tuple[str, str]]] = {
    "search_employees": ("employee_id", "get_employee"),
    "list_department_employees": ("employee_id", "get_employee"),
    "search_documents": ("document_id", "get_document"),
}

#: Document detail ask lexemes — search_documents → get_document only when present (P3).
_DOCUMENT_DETAIL_ASK: Final[re.Pattern[str]] = re.compile(
    r"(покаж|откро|реквизит|детал|карточка|карточку|card|details?|open|show)",
    re.IGNORECASE,
)

#: Max synthesis passes that may mint evidence (1st answer + 1 repair). Shares the
#: hop budget so quote-repair cannot become an open ReAct loop (SPEC-001 §6).
MAX_EVIDENCE_SYNTHESIS_PASSES: Final[int] = 2

#: Explicit truncation / empty-OCR markers that mean the fence is incomplete.
_TRUNCATION_MARKERS: Final[tuple[str, ...]] = (
    "[attachment body truncated]",
    "[attachment extraction truncated]",
    "[attachment context truncated",
    "[file text truncated",
    "[mcp truncated",
    "[worker truncated",
)

#: Machine marker our own attachment services put on a body they synthesised because no
#: text could be extracted. A whole line equal to this marker is the *only* lawful
#: definition of a notice: a document that merely contains the phrase inside a sentence
#: is the user's text, not our notice.
EXTRACTION_NOTICE_MARK: Final[str] = "[attachment: no text extracted]"

#: NOTICE bodies that tell the model to call read_attachment (empty OCR path). Kept for
#: the re-read heuristic only: it answers "does this fence look incomplete", not "is this
#: our notice" — the latter is :meth:`ResearcherObservationPolicy.is_extraction_notice`.
_EMPTY_NOTICE_MARKERS: Final[tuple[str, ...]] = (
    EXTRACTION_NOTICE_MARK.casefold(),
    "текст не извлечён",
    "вызови platform.read_attachment",
    "call platform.read_attachment",
    "full text unavailable",
)


class ResearcherObservationPolicy:
    """Decide whether a ``read_attachment`` hop is required."""

    max_tool_hops: Final[int] = MAX_TOOL_HOPS

    @classmethod
    def hop_ceiling(cls, max_tool_hops: int | None = None) -> int:
        """Effective hop ceiling for this turn (policy.yaml per-intent, else default)."""
        if max_tool_hops is None or max_tool_hops < 1:
            return cls.max_tool_hops
        return max_tool_hops

    @classmethod
    def is_extraction_notice(cls, text: str | None) -> bool:
        """True only when our own service notice is the body, not user text quoting it.

        The test is structural: the machine marker must occupy a **whole line** within the
        first three non-empty lines (our fence writers put it at the top, under at most a
        ``> [!CAUTION]`` banner). A substring match would classify a document that says
        «the marker is [attachment: no text extracted]» as a notice and silently discard
        the user's own document — the false positive this rule exists to prevent.
        """
        seen = 0
        for raw in (text or "").splitlines():
            line = raw.strip().lstrip(">").strip()
            if not line:
                continue
            if line == EXTRACTION_NOTICE_MARK:
                return True
            seen += 1
            if seen >= 3:
                break
        return False

    @classmethod
    def evidence_incomplete(cls, text: str | None) -> bool:
        """True when fence/tool body carries an explicit incompleteness marker."""
        lowered = (text or "").casefold()
        if not lowered.strip():
            return False
        if any(marker in lowered for marker in _TRUNCATION_MARKERS):
            return True
        return any(marker in lowered for marker in _EMPTY_NOTICE_MARKERS)

    @classmethod
    def needs_tool_reread(
        cls,
        *,
        attached_files: str | None,
        tool_result: str | None = None,
        completed_hops: int = 0,
        max_tool_hops: int | None = None,
    ) -> bool:
        """True when another tool hop is still allowed and evidence is incomplete.

        ``completed_hops`` is the number of tool calls already finished this turn.
        """
        if completed_hops >= cls.hop_ceiling(max_tool_hops):
            return False
        return cls.evidence_incomplete(attached_files) or cls.evidence_incomplete(tool_result)

    @classmethod
    def should_force_read_plan(
        cls,
        *,
        attached_files: str | None,
        already_direct_read: bool,
    ) -> bool:
        """Planner/worker: truncated/NOTICE fences must not stay on reason_only dump."""
        if already_direct_read:
            return False
        return cls.evidence_incomplete(attached_files)

    @classmethod
    def should_evidence_repair(
        cls,
        *,
        measured_status: str,
        has_source_body: bool,
        completed_synthesis_passes: int,
        body_fully_mapped: bool = False,
    ) -> bool:
        """True when one quote-acquiring synthesis repair is still allowed.

        Living assistant P0: ``no_evidence`` after a real attachment body must try to
        *acquire* verbatim quotes (map/extract) before ``honest_refusal``. A repair
        without new evidence is forbidden (SPEC-001 §6); this gate only allows another
        pass that reads the same body again for extractive anchors.

        ``body_fully_mapped`` closes the "new evidence" hole: when the first map already
        read every planned slice and minted nothing, a second forced map of the same
        slices is a duplicate call with no new evidence — skip it (budget + SPEC-001 §6).

        Critic quality loops intentionally do *not* recover grounding refusals —
        repair stays on Researcher + this observation gate (P2 / SPEC-001 §6).
        """
        if completed_synthesis_passes >= MAX_EVIDENCE_SYNTHESIS_PASSES:
            return False
        if (measured_status or "").strip() != "no_evidence":
            return False
        if body_fully_mapped:
            return False
        return bool(has_source_body)

    @classmethod
    def should_unread_field_search(
        cls,
        *,
        factual_ask: bool,
        pending_fields: tuple[str, ...],
        unread_chunks_remain: bool,
        completed_hops: int,
        max_tool_hops: int | None = None,
    ) -> bool:
        """P4: another map hop over unread chunks while requisite fields are still open."""
        if not factual_ask or not pending_fields:
            return False
        if not unread_chunks_remain:
            return False
        return completed_hops < cls.hop_ceiling(max_tool_hops)

    @classmethod
    def should_attachment_world_fallback(
        cls,
        *,
        answer_source: str,
        prior_tool: str,
        empty_mcp: bool,
        completed_hops: int,
        max_tool_hops: int | None = None,
    ) -> bool:
        """True when empty ``search_knowledge`` must re-acquire from thread uploads.

        P1 living / ADR 0032: Continuity world ``thread_attachments`` means the answer
        lives in uploads, not the knowledge corpus. Empty knowledge hits must not become
        a clarify «нет данных» while MinIO still holds the dialog files — one budgeted
        ``read_attachment`` hop instead (same ceiling as truncation reread).
        """
        if completed_hops >= cls.hop_ceiling(max_tool_hops):
            return False
        if not empty_mcp:
            return False
        if (prior_tool or "").strip() != "search_knowledge":
            return False
        return (answer_source or "").strip() == "thread_attachments"

    @classmethod
    def document_detail_ask(cls, user_text: str | None) -> bool:
        """True when the ask wants a document card / requisites (search→get_document)."""
        _ = cls
        return bool(_DOCUMENT_DETAIL_ASK.search(user_text or ""))

    @classmethod
    def edms_hydrate_target(
        cls,
        *,
        prior_tool: str,
        tool_result: str | None,
        completed_hops: int,
        max_tool_hops: int | None = None,
        user_text: str | None = None,
    ) -> tuple[str, dict[str, object]] | None:
        """When a search returned exactly one id, return ``(next_tool, args)`` to hydrate.

        Playbook: search_employees → get_employee; search_documents → get_document.
        Document hydrate requires a detail ask («покажи» / «реквизиты» / …).
        Multi-hit lists stay for synthesis / user pick — never invent a choice id.
        Empty hits → no id.
        """
        if completed_hops >= cls.hop_ceiling(max_tool_hops):
            return None
        tool = (prior_tool or "").strip()
        if tool not in _EDMS_HYDRATE_FROM:
            return None
        if tool == "search_documents" and not cls.document_detail_ask(user_text):
            return None
        id_key, next_tool = _EDMS_HYDRATE_TO[tool]
        entity_id = cls._single_hit_id(tool_result, id_key=id_key)
        if not entity_id:
            return None
        return next_tool, {id_key: entity_id}

    @classmethod
    def employee_hit_labels(cls, tool_result: str | None) -> tuple[str, ...]:
        """Display labels for multi-hit ``search_employees`` (never «файл»)."""
        hits = cls._parse_hits(tool_result)
        labels: list[str] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            name = str(hit.get("display_name") or "").strip()
            post = ""
            raw_post = hit.get("post")
            if isinstance(raw_post, dict):
                post = str(raw_post.get("name") or "").strip()
            elif isinstance(raw_post, str):
                post = raw_post.strip()
            dept = str(hit.get("department") or "").strip()
            if not name:
                eid = str(hit.get("employee_id") or "").strip()
                name = f"сотрудник {eid[:8]}" if eid else ""
            if not name:
                continue
            suffix_parts = [p for p in (post, dept) if p]
            label = f"{name} ({', '.join(suffix_parts)})" if suffix_parts else name
            labels.append(label[:200])
        return tuple(labels)

    @classmethod
    def document_hit_labels(cls, tool_result: str | None) -> tuple[str, ...]:
        """Display labels for multi-hit ``search_documents`` (closed choice, no invented id)."""
        _ = cls
        hits = cls._parse_hits(tool_result)
        labels: list[str] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            title = str(hit.get("title") or "").strip()
            reg = str(hit.get("reg_number") or "").strip()
            corr = hit.get("correspondent")
            corr_name = ""
            if isinstance(corr, dict):
                corr_name = str(corr.get("name") or "").strip()
            elif isinstance(corr, str):
                corr_name = corr.strip()
            if not title:
                doc_id = str(hit.get("document_id") or "").strip()
                title = f"документ {doc_id[:8]}" if doc_id else ""
            if not title:
                continue
            bits = [p for p in (reg, corr_name) if p]
            label = f"{title} ({', '.join(bits)})" if bits else title
            labels.append(label[:200])
        return tuple(labels)

    @classmethod
    def require_verbatim_per_attachment(cls, *, source_count: int) -> bool:
        """Plural compare outcome checklist: every read body must donate ≥1 quote."""
        return source_count >= 2

    @staticmethod
    def _parse_hits(tool_result: str | None) -> list[object]:
        text = (tool_result or "").strip()
        if not text:
            return []
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return []
        if not isinstance(payload, dict):
            return []
        hits = payload.get("hits")
        return list(hits) if isinstance(hits, list) else []

    @classmethod
    def _single_hit_id(cls, tool_result: str | None, *, id_key: str) -> str | None:
        hits = cls._parse_hits(tool_result)
        if len(hits) != 1 or not isinstance(hits[0], dict):
            return None
        raw = hits[0].get(id_key)
        token = str(raw or "").strip()
        return token or None


__all__ = [
    "EXTRACTION_NOTICE_MARK",
    "MAX_EVIDENCE_SYNTHESIS_PASSES",
    "MAX_TOOL_HOPS",
    "ResearcherObservationPolicy",
]
