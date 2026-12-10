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
from palatium_ai.domain.agents.evidence import QUOTE_MAX_CHARS, Evidence, Finding
from palatium_ai.domain.policies.currency_vocab import currency_marker_pattern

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

#: Content/summary asks («что сказано про срок») stay on the verbatim sentence path:
#: the user asks what the document says, not for one field value. A requisites word
#: wins over this guard («что указано в реквизитах?» is still a field ask).
_CONTENT_ASK = re.compile(
    r"(?:"
    r"что\s+(?:там\s+)?(?:сказано|указано|написано|говорится)"
    r"|расскажи|опиши|в\s+ч[её]м\s+суть"
    r"|what\s+(?:does|do|is)\s+.*?(?:say|said|state|stated|written|mention)"
    r"|summari[sz]e|describe"
    r")",
    re.IGNORECASE,
)

#: Role words that introduce a party in a requisites block. Data, not a branch per
#: document type: a lease says «Арендодатель», a power of attorney «Доверитель», and a
#: contract of carriage «Грузоотправитель» — all of them are one label family. Plain
#: words (no regex metacharacters) so the same table can drive ask classification.
PARTY_ROLE_WORDS: tuple[str, ...] = (
    "заказчик",
    "исполнитель",
    "поставщик",
    "покупатель",
    "продавец",
    "арендодатель",
    "арендатор",
    "наймодатель",
    "наниматель",
    "доверитель",
    "поверенный",
    "принципал",
    "грузоотправитель",
    "грузополучатель",
    "перевозчик",
    "поклажедатель",
    "хранитель",
    "комитент",
    "комиссионер",
    "лицензиар",
    "лицензиат",
    "ссудодатель",
    "ссудополучатель",
    "кредитор",
    "заёмщик",
    "заемщик",
    "гарант",
    "бенефициар",
    "цедент",
    "цессионарий",
)

#: «Сторона 1 / Сторона 2» — a two-column header, so the digit is part of the label.
PARTY_SIDE_LABEL = r"сторона(?:\s*[12])?"

#: Legal-form prefixes that make a name a party («ООО «Альфа»», «ИП …»).
PARTY_ENTITY_PREFIXES: tuple[str, ...] = (
    r"ооо",
    r"оао",
    r"зао",
    r"пао",
    r"ао",
    r"одо",
    r"чтуп",
    r"гуп",
    r"кУП",
    r"ип",
    r"фонд",
    r"учреждение",
)

#: Factual document-field asks (requisites / parties / dates / sums).
#: ``р/с`` must not match inside «киберстрахования» (N5/N9) — require slash or word edges.
#: Party roles come from ``PARTY_ROLE_WORDS``: a lease asks about «арендодатель», a
#: power of attorney about «доверитель», and neither is a document-type branch.
_FACTUAL_ASK = re.compile(
    "|".join(
        (
            "реквизит|сторон|контрагент",
            *PARTY_ROLE_WORDS,
            r"номер\s+договор|дата\s+(?:договор|заключ)",
            r"предмет\s+договор|цен[аыеу]|сумм|оплат|плат|стоим|(?<![а-яё])срок(?![а-яё])",
            r"(?<![а-яё])(?:номер|дат)",
            r"банк|(?<![а-яё])р/?с(?![а-яё])|(?<![а-яё])бик(?![а-яё])|(?<![а-яё])унп(?![а-яё])",
            # Identifiers of a party (ИНН / ОГРН / КПП) are requisites too: a letter whose
            # sender has no tax id must answer «не указан», not echo the letter (H17).
            r"(?<![а-яё])инн(?![а-яё])|(?<![а-яё])огрн(?![а-яё])|(?<![а-яё])кпп(?![а-яё])",
            r"parties|requisites?|bank\s+details|contract\s+number",
        )
    ),
    re.IGNORECASE,
)

#: Existence/absence asks over a document («есть ли в договоре условие X?»).
_EXISTENCE_ASK = re.compile(
    r"(?:"
    r"есть\s+ли|имеется\s+ли|предусмотрен\w*\s+ли|содержит\s+ли|упомина\w*\s+ли"
    r"|is\s+there|does\s+.*?(?:mention|include|contain)"
    r")",
    re.IGNORECASE,
)

#: The document/scene noun that follows the existence verb; not part of the topic.
_DOC_NOUN = re.compile(
    r"^(?:в|во|на|within|in)\s+(?:договор\w*|документ\w*|файл\w*|текст\w*|contract|document|file)\s*",
    re.IGNORECASE,
)

#: Topic leaders that name the kind of clause but carry no searchable value.
_TOPIC_LEADER = re.compile(
    r"^(?:условие|условия|пункт|раздел|статья|clause|section|term)\s*(?:о|об|about|on)?\s*",
    re.IGNORECASE,
)

#: Words that cannot prove the topic is present on their own.
_TOPIC_STOP = frozenset(
    {
        "условие",
        "условия",
        "условиях",
        "пункт",
        "раздел",
        "статья",
        "договор",
        "договоре",
        "документ",
        "документе",
        "файл",
        "файле",
        "текст",
        "тексте",
        "есть",
        "имеется",
        "предусмотрено",
        "предусмотрен",
        "содержит",
        "на",
        "в",
        "во",
        "о",
        "об",
        "и",
        "ли",
    },
)

#: Ask → expected field ids. A requisites ask expects the full catalogue; a narrow
#: factual ask («какая сумма?») expects only its own field, so a single finding is
#: a complete answer rather than a partial one.
_FIELD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "parties": (*PARTY_ROLE_WORDS, "сторон", "контрагент", "parties", "party"),
    "number_date": ("номер", "дат", "number", "date"),
    "subject": ("предмет", "subject"),
    "price_terms": ("цена", "цен", "сумм", "оплат", "плат", "стоим", "срок", "price", "amount", "term"),
    "bank": ("банк", "расчетн", "бик", "iban", "bank", "bic"),
    "tax_id": ("инн", "унп", "огрн", "кпп", "tax id", "vat"),
    "signatures": ("подпис", "signature"),
}

#: A stem is matched at a *word start*, not as a bare substring: «дат» inside
#: «арендодатель» used to select «номер и дата» for a question about the landlord.
_FIELD_ASK_PATTERNS: dict[str, re.Pattern[str]] = {
    field_id: re.compile("|".join(rf"(?<![а-яёa-z]){re.escape(keyword)}" for keyword in keywords), re.IGNORECASE)
    for field_id, keywords in _FIELD_KEYWORDS.items()
}

_REQUISITES_ASK = re.compile(r"реквизит|requisites?", re.IGNORECASE)

#: Section headers used to locate unread chunks (agentic read).
SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "parties": ("сторон", "заказчик", "исполнитель", "контрагент"),
    "number_date": ("№", "номер", "дата", "заключ", "дг-"),
    "subject": ("предмет", "поставк", "услуг", "оборудован"),
    "price_terms": ("цена", "сумм", "оплат", "срок", "аванс", "руб"),
    "bank": ("реквизит", "р/с", "расчетн", "бик", "банк", "by00", "by11"),
    "tax_id": ("инн", "унп", "огрн", "кпп"),
    "signatures": ("подпис", "м.п.", "signature"),
}

FIELD_LABELS_RU: dict[str, str] = {
    "parties": "Стороны",
    "number_date": "Номер и дата",
    "subject": "Предмет",
    "price_terms": "Цена и срок оплаты",
    "bank": "Банковские реквизиты",
    "tax_id": "ИНН",
    "signatures": "Подписи",
}

#: Default expected fields for a requisites ask (matches TaskState subgoals).
DEFAULT_REQUISITE_FIELDS: tuple[str, ...] = (
    "parties",
    "number_date",
    "subject",
    "price_terms",
    "bank",
    "signatures",
)

#: Fields whose extractor returns one atomic value (id, date, name, IBAN, signatory).
#: Only these may be compared with a free-text answer: ``subject`` is a paragraph by
#: construction and a rewrite of it would always look "invented".
_ATOMIC_VALUE_FIELDS: frozenset[str] = frozenset({"parties", "number_date", "price_terms", "bank", "signatures", "tax_id"})

#: Payment *clause* shaped value («оплата производится в течение …»), not a value.
_PARAPHRASE_SHAPED = re.compile(r"^\s*оплат", re.IGNORECASE)

#: Field label a value may carry in prose («Поручитель: ООО …», «ИНН 190000021»). Kept as
#: a bare body (no inline flags) so it can be embedded in another pattern under ``re.I``.
_EXCISION_LABEL_LEAD = (
    r"(?<![а-яёa-z])(?:"
    + "|".join(
        (
            *PARTY_ROLE_WORDS,
            r"сторон[аы]?",
            r"номер",
            r"дат[аы]?",
            r"сумм[аы]?",
            r"цен[аы]",
            r"стоимост[ьи]",
            r"инн",
            r"унп",
            r"огрн",
            r"кпп",
            r"бик",
            r"р/с",
            r"расч[её]тн\w*",
        )
    )
    + r")"
)

#: Label directly in front of a value («Поручитель: ООО …», «ИНН 190000021»). No end anchor:
#: the label group must sit *immediately* before the value span, otherwise it never matches.
_EXCISION_LABEL_BODY = _EXCISION_LABEL_LEAD + r"\s*(?:[:—–-]|№)?\s*"

#: Label left without a value once the span was cut («Заказчик — ,», «р/с .»).
_DANGLING_LABEL = re.compile(rf"(?i){_EXCISION_LABEL_LEAD}\s*(?:[:—–-]|№)\s*(?=[,.;:!?]|$)")

#: Content tokens of a sentence; a lone label («Поручитель.») is not an answer.
_CONTENT_TOKEN = re.compile(r"[0-9a-zа-яё]+")
_MIN_SENTENCE_TOKENS = 2


def _sentence_survives(sentence: str) -> bool:
    """A sentence that lost its value is kept only if it still says something.

    «Поручитель.» / «Итого:» are labels whose value was cut: they carry no answer and
    would read as an artefact, so they are dropped whole (owner conditions 3a/3c).
    """
    return len(_CONTENT_TOKEN.findall(sentence.casefold())) >= _MIN_SENTENCE_TOKENS


#: Shorter prefixes of a captured value are labels («ООО», «№»), not evidence of grounding.
_MIN_PREFIX_VALUE_CHARS = 5

_PUNCT_STRIP = re.compile(r"[\s\u00a0,;:«»\"'`]+")
_DATE_SEP = re.compile(r"[./\-]")
_NUMBER_GROUP = re.compile(r"(?<=\d)[\s\u00a0](?=\d)")
#: Word break inside a match key: keeps «дг8726» apart from a following date's digits.
_SPACE_KEY = "\x00"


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
        if _CONTENT_ASK.search(text) is not None and _REQUISITES_ASK.search(text) is None:
            return "other"
        if _FACTUAL_ASK.search(text) is not None:
            return "factual_fields"
        return "other"

    @classmethod
    def expected_fields_for_ask(cls, user_text: str) -> tuple[str, ...]:
        """Data-driven field set: a broad requisites ask expects the catalogue.

        A narrow ask («какая сумма?») expects only the field it names.
        """
        text = (user_text or "").casefold()
        if not text:
            return DEFAULT_REQUISITE_FIELDS
        if _REQUISITES_ASK.search(text) is not None:
            return DEFAULT_REQUISITE_FIELDS
        selected = tuple(field_id for field_id, pattern in _FIELD_ASK_PATTERNS.items() if pattern.search(text))
        return selected or DEFAULT_REQUISITE_FIELDS

    @classmethod
    def absent_topic(cls, user_text: str) -> str | None:
        """The object of an existence ask («есть ли в договоре условие X?» → «условие X»).

        The label is the user's own phrase — never a built-in topic. ``None`` when the
        ask is not an existence question, so callers do not guess absence.
        """
        text = " ".join((user_text or "").split())
        match = _EXISTENCE_ASK.search(text)
        if match is None:
            return None
        rest = text[match.end() :].strip(" ?!.,:;—-")
        rest = _DOC_NOUN.sub("", rest).strip(" ?!.,:;—-")
        if len(rest) < 3:
            return None
        return rest

    @classmethod
    def topic_present_in_source(cls, topic: str, source_text: str) -> bool:
        """Conservatively decide whether the topic's content words occur in the source.

        Returns ``True`` when the topic is too generic to prove absence: callers then
        fall back to the ordinary LLM path instead of asserting «не найдено».
        """
        leaderless = _TOPIC_LEADER.sub("", topic)
        tokens = [
            token
            for token in re.findall(r"[a-zа-яё0-9]+", normalize_for_match(leaderless))
            if len(token) >= 3 and token not in _TOPIC_STOP
        ]
        if not tokens:
            return True
        haystack = normalize_for_match(source_text)
        for token in tokens:
            stem = token[:6] if len(token) >= 7 else token
            if stem in haystack:
                return True
        return False

    @classmethod
    def normalize_value(cls, text: str) -> str:
        """Containment key: whitespace/case/ё + drop grouping spaces and light punct."""
        base = normalize_for_match(text)
        base = _NUMBER_GROUP.sub("", base)
        base = _DATE_SEP.sub("", base)
        return _PUNCT_STRIP.sub("", base)

    @classmethod
    def _match_key(cls, text: str) -> str:
        """Containment key that keeps word breaks as a sentinel (see ``_contains_value``).

        ``normalize_value`` glues neighbouring tokens («ДГ-87/26» + «12.01.2026» →
        «дг872612012026»), so a sourced value would look digit-bounded on the right. The
        sentinel preserves the boundary without splitting grouped thousands.
        """
        base = _NUMBER_GROUP.sub("", normalize_for_match(text))
        return _PUNCT_STRIP.sub("", _DATE_SEP.sub("", base.replace(" ", _SPACE_KEY)))

    @classmethod
    def value_in_fragment(cls, value: str, fragment: str) -> bool:
        needle = cls._match_key(value)
        if len(cls.normalize_value(value)) < 3:
            return False
        return _contains_value(cls._match_key(fragment), needle)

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
        if "tax_id" in wanted:
            hits.extend(_extract_tax_id(source_text))
        if "signatures" in wanted:
            hits.extend(_extract_signatures(source_text))
        # Drop any hit whose value is not actually in its fragment (defense), then
        # collapse containment duplicates per field: a bank row already proves the bare
        # IBAN, and a full party line already proves the short name (N3/N8 duplication).
        present = [h for h in hits if cls.value_in_fragment(h.value, h.fragment)]
        return cls._dedupe_contained(present)

    @classmethod
    def _dedupe_contained(cls, hits: list[FieldValueHit]) -> tuple[FieldValueHit, ...]:
        """One hit per value family: keep the widest span, drop the pieces it contains."""
        kept: list[FieldValueHit] = []
        for hit in hits:
            needle = cls.normalize_value(hit.value)
            if not needle:
                continue
            dropped = False
            for index, previous in enumerate(kept):
                if previous.field_id != hit.field_id:
                    continue
                other = cls.normalize_value(previous.value)
                if needle == other or needle in other:
                    dropped = True
                    break
                if other in needle:
                    kept[index] = hit
                    dropped = True
                    break
            if not dropped:
                kept.append(hit)
        return tuple(kept)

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
                    claim=f"{label}: {_display_value(hit.value)}"[:500],
                    kind="fact",
                    evidence=(Evidence(attachment_id=attachment_id, quote=fragment[:QUOTE_MAX_CHARS]),),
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
        """Values mentioned in the answer that are **not** in the source (N10 inject).

        Only *atomic* shapes are compared. ``subject`` and the «payment is made …»
        clause are paragraph paraphrases by construction, so testing them against the
        source would report every faithful summary as invented; both are dropped here.
        """
        comparable = tuple(field_id for field_id in fields if field_id in _ATOMIC_VALUE_FIELDS)
        hits = cls.extract_field_hits(answer, fields=comparable)
        return tuple(
            hit.value
            for hit in hits
            if not _PARAPHRASE_SHAPED.match(hit.value) and not cls._value_is_grounded(hit.value, source_text)
        )

    @classmethod
    def _value_is_grounded(cls, value: str, source_text: str) -> bool:
        """True when the value, or its leading token run, occurs in the source.

        Extractors capture a row or line, so an answer naming the same field may carry
        trailing prose («№ ДГ-87/26 закрепляет поставку»). The value is still the sourced
        identifier, and calling the whole run invented would delete a correct sentence.
        A prefix only counts when it is long enough to be a value, not a label («ООО»).
        """
        if cls.find_fragment_for_value(value, source_text) is not None:
            return True
        tokens = value.split()
        for cut in range(len(tokens) - 1, 0, -1):
            prefix = " ".join(tokens[:cut])
            if len(cls.normalize_value(prefix)) < _MIN_PREFIX_VALUE_CHARS:
                break
            if cls.find_fragment_for_value(prefix, source_text) is not None:
                return True
        return False

    @classmethod
    def drop_values(cls, answer: str, values: tuple[str, ...]) -> str:
        """Cut the invented span (with a glued field label); keep the rest of the answer.

        P4 excision (P9 C1/C3): the strict value check is a *narrowing*, not a rewrite —
        the model's prose is the answer, and replacing it with a findings dump or a
        refusal template is the defect this replaces. A value the source does not hold
        goes away; every sentence that does not carry it survives.
        """
        cleaned = answer or ""
        for value in sorted((value.strip() for value in values if value and value.strip()), key=len, reverse=True):
            cleaned = re.sub(rf"(?i)(?:{_EXCISION_LABEL_BODY})?{re.escape(value)}", "", cleaned)
        return _tidy_excision(cleaned)

    @classmethod
    def excise_unfounded_values(
        cls,
        *,
        answer: str,
        source_text: str,
        fields: tuple[str, ...] = DEFAULT_REQUISITE_FIELDS,
    ) -> tuple[str, tuple[str, ...]]:
        """``(rewritten answer, removed values)`` — one call for the strict P4 seam."""
        invented = cls.filter_answer_values(answer=answer, source_text=source_text, fields=fields)
        if not invented:
            return answer, ()
        return cls.drop_values(answer, invented), invented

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
    def absent_identifier_fields(
        cls,
        *,
        expected: tuple[str, ...],
        findings: tuple[Finding, ...],
        source_text: str,
    ) -> tuple[str, ...]:
        """Pending identifier fields whose *label* never occurs in the body.

        A label-anchored extractor can miss for two different reasons, and only one of
        them licenses an absence claim: if the label («ИНН») is nowhere in the text, the
        requisite is absent; if the label is there but the digits did not parse, we simply
        did not understand that line — the turn stays on the LLM path. Adding an identifier
        is a row in ``_IDENTIFIER_LABELS``, not a branch here.
        """
        pending = cls.pending_fields(expected=expected, findings=findings)
        claimable: list[str] = []
        for field_id in pending:
            label = _IDENTIFIER_LABELS.get(field_id)
            if label is not None and label.search(source_text) is None:
                claimable.append(field_id)
        return tuple(claimable)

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


_IBAN = re.compile(r"\bBY[0-9A-Z]{10,}\b", re.IGNORECASE)
#: SWIFT/BIC: four bank letters + country code + location/branch. A requisites table
#: puts it in its own row («Банк … BIC UNBSBY2Z»), away from the account number.
_BIC = re.compile(r"\b[A-Z]{4}BY[0-9A-Z]{2,5}\b", re.IGNORECASE)

#: Party identifier with its label: the digits alone are not a requisite (see extractor).
_TAX_ID = re.compile(
    r"(?<![а-яёa-z])(?:инн|унп|огрн|кпп|tax\s+id|vat(?:\s+(?:number|id))?)\s*(?:№)?\s*[:\-]?\s*\d{9,12}(?!\d)",
    re.IGNORECASE,
)

#: The label each identifier extractor anchors on (see ``absent_identifier_fields``).
#: A label that never occurs is proof of absence; a label without a parsed value is not.
_IDENTIFIER_LABELS: dict[str, re.Pattern[str]] = {
    "tax_id": re.compile(
        r"(?<![а-яёa-z])(?:инн|унп|огрн|кпп|tax\s+id|vat(?:\s+(?:number|id))?)(?![а-яёa-z])",
        re.IGNORECASE,
    ),
}
#: Money amount with either grouping (thousands) or decimal separator: «48 700,50».
_MONEY_AMOUNT = r"\d{1,3}(?:[\s\u00a0]\d{3})*(?:[.,]\d{1,2})?"
#: Currency vocabulary is reference data (``currency_vocab``), not a code branch: a code,
#: symbol or word form from the table turns a number into a *price*.
_MONEY_CURRENCY = currency_marker_pattern()


def _contains_value(haystack: str, needle: str) -> bool:
    """``needle`` occurs as a *whole value*, not as a fragment of a longer number.

    ``normalize_value`` drops grouping spaces and separators, so «5000» is a substring of
    «50000» and «250 000» of «1 250 000». A value bounded by digits on either edge is a
    different value (owner condition 3b): such a match is rejected.
    """
    start = haystack.find(needle)
    while start != -1:
        end = start + len(needle)
        left_ok = not (needle[0].isdigit() and start > 0 and haystack[start - 1].isdigit())
        right_ok = not (needle[-1].isdigit() and end < len(haystack) and haystack[end].isdigit())
        if left_ok and right_ok:
            return True
        start = haystack.find(needle, start + 1)
    return False


def _tidy_excision(text: str) -> str:
    """Collapse the gaps a removed value leaves, without leaving artefacts (3c).

    Order matters: kill empty brackets, drop labels whose value is gone, then collapse
    orphan punctuation («, .», «— ,») and finally drop sentences that lost all content.
    """
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"\(\s*\)|\[\s*\]|\{\s*\}", "", cleaned)
    cleaned = _DANGLING_LABEL.sub("", cleaned)
    cleaned = re.sub(r"([,;:—–-])\s*(?=[,.;:!?])", "", cleaned)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,;:—–-])\s*([,.;:!?])", r"\2", cleaned)
    lines: list[str] = []
    for line in cleaned.split("\n"):
        sentences = [sentence.strip(" \t,;:—–-") for sentence in re.split(r"(?<=[.!?])\s+", line) if _sentence_survives(sentence)]
        if sentences:
            lines.append(" ".join(sentences))
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _display_value(value: str) -> str:
    """Readable claim value: a table row keeps its cells, separated by « · » not tabs."""
    if len(re.findall(r"_{2,}", value)) > 0:
        # Signature line: «Заказчик: ____ / Сидоров И.И. /» → «Заказчик: Сидоров И.И.»
        cleaned = re.sub(r"_{2,}", " ", value)
        cleaned = re.sub(r"\s*/\s*", " ", cleaned)
        return " ".join(cleaned.split())
    cells = [cell.strip() for cell in value.split("\t")]
    return " · ".join(cell for cell in cells if cell) if len(cells) > 1 else " ".join(value.split())


_PARTY_ROLE_PATTERN = "|".join((PARTY_SIDE_LABEL, *PARTY_ROLE_WORDS))
_PARTY_ENTITY_PATTERN = rf"(?:{'|'.join(PARTY_ENTITY_PREFIXES)})\s*[«\"][^»\"]+[»\"]"
_PARTY_CUT = re.compile(
    rf"\t|\s+(?=(?:р/?с|расчетн|банк|БИК)\b)|\s+(?=(?:{_PARTY_ROLE_PATTERN})[ \t]*:)",
    re.IGNORECASE,
)


def _first_cell(line: str) -> str:
    """A requisites table joins cells with tabs; «Сторона» is the first cell only."""
    return _PARTY_CUT.split(line, maxsplit=1)[0].strip()


def _extract_parties(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    # Full party line (stop at newline or the next table cell — addresses contain «г.»).
    # The role labels come from ``PARTY_ROLE_LABELS``, so a lease («Арендодатель») and a
    # power of attorney («Доверитель») are read with the same rule as «Заказчик».
    for match in re.finditer(
        rf"(?:{_PARTY_ROLE_PATTERN})[ \t]*[:\-]?[ \t]*({_PARTY_ENTITY_PATTERN}[^\n]*)",
        source,
        flags=re.IGNORECASE,
    ):
        value = _first_cell(match.group(0))
        hits.append(FieldValueHit("parties", value, _frag(source, value)))
    if not hits:
        for match in re.finditer(_PARTY_ENTITY_PATTERN, source, flags=re.IGNORECASE):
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
    # Currency decides: «48 700,50 BYN» is a price, «10 шт.» and «26.02.2026» are not.
    # The vocabulary (codes, symbols, word forms) lives in ``currency_vocab``; both
    # «сумма + валюта» and «валюта + сумма» are read, because invoices write both.
    for pattern in (
        rf"({_MONEY_AMOUNT})(?:\s*\([^)]{{0,80}}\))?\s*{_MONEY_CURRENCY}",
        rf"{_MONEY_CURRENCY}\s*({_MONEY_AMOUNT})",
    ):
        for match in re.finditer(pattern, source, flags=re.IGNORECASE):
            value = match.group(0).strip()
            hits.append(FieldValueHit("price_terms", value, _frag(source, value)))
            break
        if hits:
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


def _extract_tax_id(source: str) -> list[FieldValueHit]:
    """Party identifiers, read only from a row that *labels* them.

    A bare nine-digit run is an invoice number as often as a tax id («Счёт № 407», a
    deadline, a quantity), so the label is what makes the digits a requisite. The whole
    matched span is the value («ИНН 190000021»), so the claim carries the label with it.
    """
    hits: list[FieldValueHit] = []
    for line in source.split("\n"):
        row = line.strip()
        if not row:
            continue
        hits.extend(FieldValueHit("tax_id", match.group(0).strip(), _frag(source, row)) for match in _TAX_ID.finditer(row))
    return hits


def _extract_bank(source: str) -> list[FieldValueHit]:
    hits: list[FieldValueHit] = []
    # A requisites table is one *field* per row: «Расчётный счёт» carries the IBAN,
    # «Банк» carries the BIC. Taking only IBAN rows and returning early dropped the BIC
    # whenever the table split the two (H6: account on one row, BIC on the next). A row
    # is still the unit of proof — it keeps «чей счёт» attached to the number.
    for line in source.split("\n"):
        row = line.strip()
        if "\t" not in row:
            continue
        if _IBAN.search(row) is None and _BIC.search(row) is None:
            continue
        hits.append(FieldValueHit("bank", row, _frag(source, row)))
    if hits:
        return hits
    for match in re.finditer(
        r"(?:р/?с|расчетн[^\n]{0,20})\s*[:\-]?\s*(BY[0-9A-Z]{10,})",
        source,
        flags=re.IGNORECASE,
    ):
        value = match.group(0).strip()
        hits.append(FieldValueHit("bank", value, _frag(source, value)))
    # Prose without a table: the IBAN, then the BIC (headers live in another cell).
    if not hits:
        for match in re.finditer(r"\b(BY[0-9A-Z]{20,})\b", source, flags=re.IGNORECASE):
            value = match.group(1).strip()
            hits.append(FieldValueHit("bank", value, _frag(source, value)))
    for match in re.finditer(r"(?:бик\s*[:\-]?\s*)?([A-Z]{4}BY[0-9A-Z]{2,})", source, flags=re.IGNORECASE):
        value = match.group(0).strip()
        if len(value) < 8:
            continue
        hits.append(FieldValueHit("bank", value, _frag(source, value)))
    return hits


_SIGNATURE_ROLE = re.compile(
    r"(?:заказчик|исполнитель|поставщик|покупател|подпис|директор|руководител|signature|authori[sz]ed)",
    re.IGNORECASE,
)
_SIGNATURE_SLOT = re.compile(r"_{3,}")


def _extract_signatures(source: str) -> list[FieldValueHit]:
    """Signature blocks: a role + a blank slot + a printed name («/ Сидоров И.И. /»).

    Conservative on purpose: a line must carry an underscore slot and a slash-delimited
    name; a bare «Подписи сторон» heading without a signatory proves nothing.
    """
    hits: list[FieldValueHit] = []
    for line in source.split("\n"):
        row = line.strip()
        if len(row) > 300 or _SIGNATURE_SLOT.search(row) is None:
            continue
        if "/" not in row or _SIGNATURE_ROLE.search(row) is None:
            continue
        hits.append(FieldValueHit("signatures", row, _frag(source, row)))
    return hits


__all__ = [
    "DEFAULT_REQUISITE_FIELDS",
    "FIELD_LABELS_RU",
    "SECTION_KEYWORDS",
    "AskGroundingClass",
    "FieldValueHit",
    "ValueGroundingPolicy",
]
