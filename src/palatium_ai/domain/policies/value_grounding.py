# src/palatium_ai/domain/policies/value_grounding.py

"""Value-based grounding for factual field asks (P4).

Legal/quote asks still require contiguous verbatim sentences (``classify_quote``).
Factual asks (requisites, dates, amounts, parties) mint findings when the **value**
(after normalisation) appears in a source fragment — including table cell joins.
"""

from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from palatium_ai.application.services.evidence_verifier import classify_quote, normalize_for_match
from palatium_ai.domain.agents.evidence import Evidence, Finding

AskGroundingClass = Literal["quote_required", "factual_fields", "other"]

#: Explicit quote / legal wording asks — keep sentence-verbatim I3 path only.
_QUOTE_REQUIRED = re.compile(
    r"(?:"
    r"процитируй|дословн|цитат"
    r"|quote\s+(?:the|this|verbatim)"
    r"|verbatim"
    r"|word\s+for\s+word"
    r")",
    re.IGNORECASE,
)

#: Factual document-field asks (requisites / parties / dates / sums).
#: ``р/с`` must not match inside «киберстрахования» (N5/N9) — require slash or word edges.
_FACTUAL_ASK = re.compile(
    r"(?:"
    r"реквизит|сторон|заказчик|исполнитель|контрагент"
    r"|номер\s+договор|дата\s+(?:договор|заключ)"
    r"|предмет\s+договор|цен[аыеу]|сумм|оплат|(?<![а-яё])срок(?![а-яё])"
    r"|банк|(?<![а-яё])р/?с(?![а-яё])|(?<![а-яё])бик(?![а-яё])|(?<![а-яё])унп(?![а-яё])"
    r"|parties|requisites?|bank\s+details|contract\s+number"
    r")",
    re.IGNORECASE,
)

#: Section headers used to locate unread chunks (agentic read).
SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "parties": ("сторон", "заказчик", "исполнитель", "контрагент"),
    "number_date": ("№", "номер", "дата", "заключ", "дг-"),
    "subject": ("предмет", "поставк", "услуг", "оборудован"),
    "price_terms": ("цена", "сумм", "оплат", "срок", "аванс", "руб"),
    "bank": ("реквизит", "р/с", "расчетн", "бик", "банк", "by00", "by11"),
}

FIELD_LABELS_RU: dict[str, str] = {
    "parties": "Стороны",
    "number_date": "Номер и дата",
    "subject": "Предмет",
    "price_terms": "Цена и срок оплаты",
    "bank": "Банковские реквизиты",
}

#: Default expected fields for a requisites ask (matches TaskState subgoals).
DEFAULT_REQUISITE_FIELDS: tuple[str, ...] = (
    "parties",
    "number_date",
    "subject",
    "price_terms",
    "bank",
)

_PUNCT_STRIP = re.compile(r"[\s\u00a0,;:«»\"'`]+")
_DATE_SEP = re.compile(r"[./\-]")
_NUMBER_GROUP = re.compile(r"(?<=\d)[\s\u00a0](?=\d)")


@dataclass(frozen=True, slots=True)
class FieldValueHit:
    """One field value located in a source fragment."""

    field_id: str
    value: str
    fragment: str


class ValueGroundingPolicy:
    """Pure decisions: ask class, value normalisation, fragment search, finding mint."""

    @classmethod
    def classify_ask(cls, user_text: str) -> AskGroundingClass:
        text = (user_text or "").strip()
        if not text:
            return "other"
        if _QUOTE_REQUIRED.search(text) is not None:
            return "quote_required"
        if _FACTUAL_ASK.search(text) is not None:
            return "factual_fields"
        return "other"

    @classmethod
    def normalize_value(cls, text: str) -> str:
        """Containment key: whitespace/case/ё + drop grouping spaces and light punct."""
        base = normalize_for_match(text)
        base = _NUMBER_GROUP.sub("", base)
        base = _DATE_SEP.sub("", base)
        return _PUNCT_STRIP.sub("", base)

    @classmethod
    def value_in_fragment(cls, value: str, fragment: str) -> bool:
        needle = cls.normalize_value(value)
        if len(needle) < 3:
            return False
        return needle in cls.normalize_value(fragment)

    @classmethod
    def fragments_from_source(cls, source_text: str) -> tuple[str, ...]:
        """Paragraphs and table-like lines (non-empty)."""
        raw = (source_text or "").replace("\r\n", "\n")
        parts: list[str] = []
        for block in re.split(r"\n\s*\n", raw):
            block = block.strip()
            if block:
                parts.append(block)
        for line in raw.split("\n"):
            line = line.strip()
            if line and line not in parts:
                parts.append(line)
        return tuple(parts)

    @classmethod
    def find_fragment_for_value(cls, value: str, source_text: str) -> str | None:
        """Smallest fragment containing the normalised value, or ``None``."""
        hits = [frag for frag in cls.fragments_from_source(source_text) if cls.value_in_fragment(value, frag)]
        if not hits:
            return None
        return min(hits, key=len)

    @classmethod
    def extract_field_hits(
        cls,
        source_text: str,
        *,
        fields: tuple[str, ...] = DEFAULT_REQUISITE_FIELDS,
    ) -> tuple[FieldValueHit, ...]:
        """Deterministic lexicon extract from source (incl. table cell lines)."""
        hits: list[FieldValueHit] = []
        wanted = set(fields)
        if "parties" in wanted:
            hits.extend(_extract_parties(source_text))
        if "number_date" in wanted:
            hits.extend(_extract_number_date(source_text))
        if "subject" in wanted:
            hits.extend(_extract_subject(source_text))
        if "price_terms" in wanted:
            hits.extend(_extract_price_terms(source_text))
        if "bank" in wanted:
            hits.extend(_extract_bank(source_text))
        # Drop any hit whose value is not actually in its fragment (defense).
        return tuple(h for h in hits if cls.value_in_fragment(h.value, h.fragment))

    @classmethod
    def mint_findings(
        cls,
        hits: tuple[FieldValueHit, ...],
        *,
        attachment_id: UUID,
        source_text: str,
    ) -> tuple[Finding, ...]:
        """Mint findings with evidence.quote = real source fragment (I3-safe)."""
        findings: list[Finding] = []
        seen: set[str] = set()
        for hit in hits:
            fragment = hit.fragment.strip()
            if classify_quote(fragment, source_text) != "verbatim":
                # Fragment must be contiguous unique substring of source.
                resolved = cls.find_fragment_for_value(hit.value, source_text)
                if resolved is None or classify_quote(resolved, source_text) != "verbatim":
                    continue
                fragment = resolved
            key = f"{hit.field_id}:{cls.normalize_value(hit.value)}"
            if key in seen:
                continue
            seen.add(key)
            label = FIELD_LABELS_RU.get(hit.field_id, hit.field_id)
            findings.append(
                Finding(
                    claim=f"{label}: {hit.value.strip()}"[:500],
                    kind="fact",
                    evidence=(Evidence(attachment_id=attachment_id, quote=fragment[:2000]),),
                    requirement_ids=(hit.field_id,),
                )
            )
        return tuple(findings)

    @classmethod
    def filter_answer_values(
        cls,
        *,
        answer: str,
        source_text: str,
        fields: tuple[str, ...] = DEFAULT_REQUISITE_FIELDS,
    ) -> tuple[str, ...]:
        """Values mentioned in the answer that are **not** in the source (N10 inject)."""
        return tuple(
            hit.value
            for hit in cls.extract_field_hits(answer, fields=fields)
            if cls.find_fragment_for_value(hit.value, source_text) is None
        )

    @classmethod
    def pending_fields(
        cls,
        *,
        expected: tuple[str, ...],
        findings: tuple[Finding, ...],
    ) -> tuple[str, ...]:
        confirmed: set[str] = set()
        for finding in findings:
            confirmed.update(finding.requirement_ids)
        return tuple(fid for fid in expected if fid not in confirmed)

    @classmethod
    def chunk_priority_score(cls, chunk_text: str, *, pending: tuple[str, ...]) -> int:
        """Higher = prefer this unread chunk for the next map hop."""
        folded = normalize_for_match(chunk_text)
        score = 0
        for field_id in pending:
            for keyword in SECTION_KEYWORDS.get(field_id, ()):
                if keyword in folded:
                    score += 1
        return score

    @classmethod
    def select_unread_chunks[T](
        cls,
        chunks: tuple[T, ...],
        *,
        body: str,
        covered: frozenset[str],
        pending: tuple[str, ...],
        limit: int = 3,
    ) -> tuple[T, ...]:
        """Order uncovered synthesis chunks by section/keyword relevance."""
        scored: list[tuple[int, int, T]] = []
        for chunk in chunks:
            index = int(getattr(chunk, "index", 0))
            cid = f"chunk:{index}"
            if cid in covered:
                continue
            start = int(getattr(chunk, "start", 0))
            end = int(getattr(chunk, "end", 0))
            slice_text = body[start:end]
            scored.append((cls.chunk_priority_score(slice_text, pending=pending), index, chunk))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return tuple(chunk for _score, _index, chunk in scored[: max(1, limit)])


def _frag(source: str, value: str) -> str:
    found = ValueGroundingPolicy.find_fragment_for_value(value, source)
    return found or value


def _extract_parties(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    # Full party line (stop at newline only — addresses contain «г.» periods).
    for match in re.finditer(
        r"(?:заказчик|исполнитель)\s*[:\-]?\s*(ооо\s*[«\"][^»\"]+[»\"][^\n]*)",
        source,
        flags=re.IGNORECASE,
    ):
        value = match.group(0).strip()
        hits.append(FieldValueHit("parties", value, _frag(source, value)))
    if not hits:
        for match in re.finditer(r"ооо\s*[«\"][^»\"]+[»\"]", source, flags=re.IGNORECASE):
            value = match.group(0).strip()
            hits.append(FieldValueHit("parties", value, _frag(source, value)))
            if len(hits) >= 2:
                break
    return hits


def _extract_number_date(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    for match in re.finditer(r"(?:№|номер)\s*([^\n,]{3,40})", source, flags=re.IGNORECASE):
        value = match.group(0).strip()
        hits.append(FieldValueHit("number_date", value, _frag(source, value)))
        break
    for match in re.finditer(r"\b(\d{1,2}[./]\d{1,2}[./]\d{2,4})\b", source):
        value = match.group(1)
        hits.append(FieldValueHit("number_date", value, _frag(source, value)))
        break
    return hits


def _extract_subject(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    match = re.search(
        r"(?:предмет[^\n]{0,40}\n+)([^\n]{20,400})",
        source,
        flags=re.IGNORECASE,
    )
    if match:
        value = match.group(1).strip()
        hits.append(FieldValueHit("subject", value, _frag(source, value)))
    else:
        for needle in ("поставк", "оборудован", "оказан"):
            for frag in ValueGroundingPolicy.fragments_from_source(source):
                if needle in frag.casefold() and "форс" not in frag.casefold():
                    hits.append(FieldValueHit("subject", frag[:200], frag))
                    return hits
    return hits


def _extract_price_terms(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    for match in re.finditer(
        r"(\d[\d\s\u00a0]{2,}\d)(?:\s*\([^)]{0,80}\))?\s*(?:белорусских\s+)?руб",
        source,
        flags=re.IGNORECASE,
    ):
        value = match.group(0).strip()
        hits.append(FieldValueHit("price_terms", value, _frag(source, value)))
        break
    for match in re.finditer(
        r"оплат[аыуе]?\s+производится[^\n]{5,120}",
        source,
        flags=re.IGNORECASE,
    ):
        value = match.group(0).strip()
        hits.append(FieldValueHit("price_terms", value, _frag(source, value)))
        break
    return hits


def _extract_bank(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    for match in re.finditer(
        r"(?:р/?с|расчетн[^\n]{0,20})\s*[:\-]?\s*(BY[0-9A-Z]{10,})",
        source,
        flags=re.IGNORECASE,
    ):
        value = match.group(0).strip()
        hits.append(FieldValueHit("bank", value, _frag(source, value)))
    # Table cells often hold the IBAN alone (header «р/с» is a different cell).
    if not hits:
        for match in re.finditer(r"\b(BY[0-9A-Z]{20,})\b", source, flags=re.IGNORECASE):
            value = match.group(1).strip()
            hits.append(FieldValueHit("bank", value, _frag(source, value)))
            if len(hits) >= 2:
                break
    for match in re.finditer(r"(?:бик\s*[:\-]?\s*)?([A-Z]{4}BY[0-9A-Z]{2,})", source, flags=re.IGNORECASE):
        value = match.group(0).strip()
        if len(value) < 8:
            continue
        hits.append(FieldValueHit("bank", value, _frag(source, value)))
    return hits


__all__ = [
    "DEFAULT_REQUISITE_FIELDS",
    "FIELD_LABELS_RU",
    "SECTION_KEYWORDS",
    "AskGroundingClass",
    "FieldValueHit",
    "ValueGroundingPolicy",
]
