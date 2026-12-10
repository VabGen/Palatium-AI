# src/palatium_ai/domain/policies/contact_disclosure.py

"""Contact values are shown only when this turn asked for them (G14).

The defect this owns: the СЭД self-card carries a phone, an email and an internal
extension for every employee, and a model summarizing the card printed them in an
answer to «кто я в СЭД?» — a question that never asked for contacts. The values were
real (they came from the tool result), so a value-grounding check cannot catch them:
the rule is about *disclosure*, not about truth.

Two decisions live here, both deterministic and pure:

* ``asks_for_contacts`` — the user's own words name a contact channel. This is the
  only license to print one; a guess from the assistant's framing is not.
* ``redact`` — remove contact *values* (phone, email, extension) and the labels that
  introduce them. Code/formula blocks are exempt: a quoted program is not a card.

The rewrite never invents a replacement word: a line that held only a contact goes
away, inline values are cut with their label, and the remaining prose is kept intact.
"""

from __future__ import annotations

import re

from typing import TYPE_CHECKING, Any

from palatium_ai.domain.policies.internal_vocabulary import VERBATIM_BLOCK_TYPES
from palatium_ai.domain.policies.payload_prune import DROP_KEY, prune_payload

if TYPE_CHECKING:
    from palatium_ai.domain.content import ContentDocument

#: The user's words that license a contact answer. Closed list, matched on whole words:
#: «контакты», «телефон», «почта», «внутренний номер», «доб. 123», «email». A stem like
#: ``почт`` would also match «почти», and a false license here *is* a leak, so every
#: alternative spells the form it accepts.
_ASK_RE = re.compile(
    r"(?i)(?<![a-zа-яё])("
    r"контакт\w*|телефон\w*|тел\.|мобильн\w*|сотов\w*|"
    r"почта|почты|почте|почту|почтой|почтов\w*|e-?mail|мейл\w*|"
    r"внутренн\w*\s+(?:номер|телефон)|внутр\.?\s*(?:номер|тел\.)|"
    r"доб\.?\s*\d|extension|phone|mobile)"
    r"(?![a-zа-яё])"
)

#: ``+375 29 111 11 44``, ``8 (029) 111-11-44``, ``8 029 111 11 44``: a dial prefix
#: followed by digit groups. A bare ``\d{3,}`` is *not* here on purpose — dates, sums and
#: document numbers are not phones, and deleting them would be the worse defect.
_PHONE_RE = re.compile(
    r"(?<![\w-])(?:"
    r"\+\d{1,3}[\s-]?\(?\d{1,4}\)?(?:[\s-]?\d{2,4}){1,3}"
    r"|8[\s-]?\(\d{2,4}\)(?:[\s-]?\d{2,4}){1,3}"
    r"|8[\s-]\d{3}[\s-]\d{3}[\s-]\d{2}[\s-]\d{2}"
    r")(?![\w-])"
)

_EMAIL_PATTERN = r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
_EMAIL_RE = re.compile(_EMAIL_PATTERN)

#: ``доб. 123`` / ``внутренний 123`` / ``extension 123``: an extension is a contact value.
_EXTENSION_RE = re.compile(
    r"(?i)(?<![a-zа-яё])(?:(?:внутренн\w*|внутр\.?)\s*(?:номер|телефон)?|доб\.?|extension)\s*[:№]?\s*\d{1,5}(?!\d)"
)

#: Labels that introduce a contact value. ``Телефон: +375…`` / ``Email — a@b.c``.
#: One alternation, two consumers (redaction and exact-value removal) — the label a
#: rewrite eats must be the same label the second rule recognizes.
_LABEL_PATTERN = (
    r"(?<![a-zа-яё])(?:"
    r"телефон\w*|тел\.|моб\.?|мобильн\w*|сотов\w*|"
    r"e-?mail|эл\.?\s*почт\w*|почта|почты|почте|почту|почтой|"
    r"внутренн\w*(?:\s+(?:номер|телефон))?|внутр\.?\s*(?:номер|тел\.)|"
    r"доб\.?|extension|phone"
    r")\s*(?:[:—–-]|№)\s*"
)
_LABEL_RE = re.compile(rf"(?i){_LABEL_PATTERN}")
#: Label plus whatever contact-shaped value follows it. ``Телефон: 12345`` has no dial
#: prefix, so removing the label alone would leave the digits behind as a bare answer.
_LABELLED_VALUE_RE = re.compile(rf"(?i){_LABEL_PATTERN}(?:{_EMAIL_PATTERN}|{_PHONE_RE.pattern}|[\d][\d\s()+-]{{2,}})")

#: Fields whose value is punctuation/notation, never prose to rewrite.
_NON_TEXT_FIELDS = frozenset(
    {
        "type",
        "icon",
        "status",
        "emphasis",
        "style",
        "href",
        "url",
        "locale",
        "schema_version",
        "interaction",
        "provenance",
        "action_id",
        "kind",
        "variant",
    }
)

#: A field left with only separators after a contact goes away.
_EMPTYISH_RE = re.compile(r"^[\s,;:—–-]*$")
#: Brackets left behind when the value inside them went away: ``• ()``.
_EMPTY_BRACKETS_RE = re.compile(r"\(\s*\)|\[\s*\]|\{\s*\}")
#: A bullet whose only content was the removed value: ``• -``, ``• .``.
_BULLET_ONLY_RE = re.compile(r"^[\s•·*\-–—]+[.,;:]?$")
#: The section title that introduced the removed values: with no values left, the
#: title promises content that is not there (live d13: «Контактные данные:» + «• ()»).
_CONTACT_HEADING_RE = re.compile(
    r"(?i)^[\s•·*\-–—#]*"
    r"(?:контактн\w*(?:\s+данн\w+)?|контакты|контактная\s+информация|"
    r"contact\w*(?:\s+(?:details|information))?)"
    r"\s*[:.]?$"
)
#: Label words alone on a line after the value they introduced was cut: ``• Телефон``.
#: Same vocabulary as ``_LABEL_PATTERN`` without the separator it requires.
_LABEL_WORD_PATTERN = (
    r"(?:телефон\w*|тел\.|моб\.?|мобильн\w*|сотов\w*|"
    r"e-?mail|эл\.?\s*почт\w*|почта|почты|почте|почту|почтой|"
    r"внутренн\w*(?:\s+(?:номер|телефон))?|внутр\.?\s*(?:номер|тел\.)|"
    r"доб\.?|extension|phone)"
)
_LABEL_ONLY_LINE_RE = re.compile(rf"(?i)^[\s•·*\-–—]*{_LABEL_WORD_PATTERN}\s*[:.]?$")


class ContactDisclosurePolicy:
    """Pure policy: who may see a contact value, and how it is removed."""

    @staticmethod
    def asks_for_contacts(user_text: str) -> bool:
        """True when the user's own words name a contact channel."""
        text = user_text if isinstance(user_text, str) else ""
        return _ASK_RE.search(text) is not None

    @classmethod
    def redact_text(cls, text: str) -> str:
        """Remove contact values and their labels from one prose string."""
        if not text:
            return text
        if not (
            _EXTENSION_RE.search(text)
            or _LABELLED_VALUE_RE.search(text)
            or _LABEL_RE.search(text)
            or _EMAIL_RE.search(text)
            or _PHONE_RE.search(text)
        ):
            # Clean prose is returned untouched: the boundary must not alter spacing
            # (the schema parser and the boundary have to agree on the same payload).
            return text
        cleaned = _EXTENSION_RE.sub("", text)
        cleaned = _LABELLED_VALUE_RE.sub("", cleaned)
        cleaned = _LABEL_RE.sub("", cleaned)
        cleaned = _EMAIL_RE.sub("", cleaned)
        cleaned = _PHONE_RE.sub("", cleaned)
        return cls._tidy(cleaned)

    @classmethod
    def contact_values(cls, text: str) -> tuple[str, ...]:
        """Contact-shaped atoms in ``text`` (emails first, then phones, then extensions)."""
        values = [match.group(0) for match in _EMAIL_RE.finditer(text or "")]
        values.extend(match.group(0) for match in _PHONE_RE.finditer(text or ""))
        values.extend(match.group(0) for match in _EXTENSION_RE.finditer(text or ""))
        return tuple(dict.fromkeys(values))

    @classmethod
    def ungrounded_values(cls, *, answer: str, source_text: str) -> tuple[str, ...]:
        """Emails/phones in ``answer`` that the tool payload does not contain (G12/G14).

        Only strong contact shapes are compared. An extension is a bare small number and
        matching it against a JSON card would flag legitimate values; the disclosure gate
        covers it instead.
        """
        from palatium_ai.domain.policies.value_grounding import ValueGroundingPolicy

        if not answer or not source_text:
            return ()
        values = [
            match.group(0)
            for pattern in (_EMAIL_RE, _PHONE_RE)
            for match in pattern.finditer(answer)
            if not ValueGroundingPolicy.value_in_fragment(match.group(0), source_text)
        ]
        return tuple(dict.fromkeys(values))

    @classmethod
    def drop_values(cls, text: str, values: tuple[str, ...]) -> str:
        """Remove exact value spans (with the label glued to them) and tidy the prose."""
        if not text or not values:
            return text
        cleaned = text
        for value in sorted(values, key=len, reverse=True):
            escaped = re.escape(value)
            cleaned = re.sub(
                rf"(?i)(?<![a-zа-яё])(?:{_LABEL_PATTERN})?\s*{escaped}",
                "",
                cleaned,
            )
        return cls._tidy(cleaned)

    @classmethod
    def sanitize_text(cls, text: str) -> str:
        """One user-facing string under both rules: cut values, then orphan titles.

        The Formatter boundary works on a document; the worker's prose is emitted as
        the assistant message before that, so it needs the same rule on a plain string
        (live d13: the answer ended with «Контактные данные:» and nothing under it).
        """
        if not text:
            return text
        return cls._strip_contact_heading_lines(cls.redact_text(text))

    @classmethod
    def sanitize_document(cls, document: ContentDocument, *, asked: bool) -> ContentDocument:
        """Redact contact values from every prose string unless the turn asked for them."""
        if asked:
            return document
        payload = document.model_dump(mode="json")
        changed = cls._sanitize_node(payload)
        changed = cls._drop_contact_headings(payload) or changed
        if not changed:
            return document
        pruned = prune_payload(payload)
        if not isinstance(pruned, dict):
            return document
        return type(document).model_validate(pruned)

    # ---- internals -----------------------------------------------------

    @classmethod
    def _drop_contact_headings(cls, payload: object) -> bool:
        """Drop a contact section title whose values are gone (live d13: «• ()»).

        The title can live in its own block while the value sits in another, or end an
        answer whose values the model never printed. Once nothing contact-shaped is
        left in the document, the title promises content that is not there.
        """
        if not isinstance(payload, dict):
            return False
        if cls._payload_has_contact_value(payload):
            return False
        blocks = payload.get("blocks")
        if not isinstance(blocks, list):
            return False
        changed = False
        for block in blocks:
            if not isinstance(block, dict) or block.get(DROP_KEY):
                continue
            text = block.get("text")
            if not isinstance(text, str):
                continue
            stripped = cls._strip_contact_heading_lines(text)
            if stripped == text:
                continue
            if stripped.strip():
                block["text"] = stripped
            else:
                block[DROP_KEY] = True
            changed = True
        return changed

    @classmethod
    def _strip_contact_heading_lines(cls, text: str) -> str:
        lines = text.split("\n")
        kept = [line for line in lines if not _CONTACT_HEADING_RE.match(line.strip(" \t,;:—–-"))]
        if len(kept) == len(lines):
            return text
        return "\n".join(kept).strip("\n")

    @classmethod
    def _payload_has_contact_value(cls, node: object) -> bool:
        if isinstance(node, dict):
            if node.get(DROP_KEY):
                return False
            return any(cls._payload_has_contact_value(value) for value in node.values())
        if isinstance(node, list):
            return any(cls._payload_has_contact_value(value) for value in node)
        if isinstance(node, str):
            return bool(_PHONE_RE.search(node) or _EMAIL_RE.search(node) or _EXTENSION_RE.search(node))
        return False

    @classmethod
    def _sanitize_node(cls, node: object) -> bool:
        if isinstance(node, dict):
            if node.get("type") in VERBATIM_BLOCK_TYPES:
                return False
            return cls._sanitize_mapping(node)
        if isinstance(node, list):
            return cls._sanitize_sequence(node)
        return False

    @classmethod
    def _tidy(cls, text: str) -> str:
        """Collapse the gaps a removed value leaves; drop lines that held only the value."""
        cleaned = re.sub(r"[ \t]{2,}", " ", text)
        cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
        cleaned = _EMPTY_BRACKETS_RE.sub("", cleaned)
        lines = [line.strip(" \t,;:—–-") for line in cleaned.split("\n")]
        kept = [
            line
            for line in lines
            if line
            and not _EMPTYISH_RE.match(line)
            and not _BULLET_ONLY_RE.match(line)
            and not _CONTACT_HEADING_RE.match(line)
            and not _LABEL_ONLY_LINE_RE.match(line)
        ]
        return "\n".join(kept)

    @classmethod
    def _sanitize_mapping(cls, node: dict[str, Any]) -> bool:
        changed = False
        emptied = False
        for key, value in node.items():
            if isinstance(value, str):
                if key in _NON_TEXT_FIELDS:
                    continue
                clean = cls.redact_text(value)
                if clean == value:
                    continue
                node[key] = clean
                changed = True
                if value.strip() and not clean.strip():
                    emptied = True
            elif isinstance(value, dict | list):
                changed = cls._sanitize_node(value) or changed
        if emptied:
            node[DROP_KEY] = True
        return changed

    @classmethod
    def _sanitize_sequence(cls, node: list[Any]) -> bool:
        changed = False
        for index, value in enumerate(node):
            if isinstance(value, str):
                clean = cls.redact_text(value)
                if clean != value:
                    node[index] = clean
                    changed = True
            elif isinstance(value, dict | list):
                changed = cls._sanitize_node(value) or changed
        return changed


__all__ = ["ContactDisclosurePolicy"]
