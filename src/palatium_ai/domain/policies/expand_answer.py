# src/palatium_ai/domain/policies/expand_answer.py

"""Quality gate for transformation=expand over a file (alive / 055).

An expand after a file brief must *add* explanation grounded in the fence
(meaning of conditions, how numbers combine, explicit limits). It must not:

* near-duplicate the previous answer (passport retell with new headings);
* invent hedges («обычно», «как правило»);
* introduce content tokens absent from both the file and a small binder set;
* answer in a script that conflicts with the thread locale (``prose_matches_locale``).

Structural checks only — no phrase lists of domain terms (055).
"""

from __future__ import annotations

import re

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.memory.tool_output import strip_untrusted_tool_output
from palatium_ai.domain.policies.locale import ReplyLocalePolicy

_DATE_RE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}")
#: Same date, different notation: «03.02.2026» / «3/2/26» — compared as (day, month, year).
_DATE_NUMERIC_RE = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{2,4})\b")
#: «3 февраля 2026» / «3 February 2026» — month word resolved through the ordinal map.
_DATE_MONTH_NAME_RE = re.compile(r"\b(\d{1,2})\s+([^\W\d_]+)\.?\s+(\d{4})\b")
#: «поясни пункт 3» / «раздел 5» / «п. 2» / «clause 1» — structural ordinal, not topics.
_CLAUSE_ORDINAL_RE = re.compile(
    r"(?:"
    r"пункт(?:е|у|а|ом)?|"
    r"раздел(?:е|у|а|ом)?|"
    r"section|"
    r"п\.|"
    r"позици(?:я|и|ей)|"
    r"clause|"
    r"item|"
    r"§"
    r")\s*№?\s*(\d{1,3})\b",
    re.IGNORECASE,
)
#: Line-leading markers that mint a numbered clause in the fence.
_CLAUSE_LINE_RE = re.compile(
    r"^(?:"
    r"#{1,6}\s*)?"
    r"(?:"
    r"(?:пункт|раздел|section|п\.|позици(?:я|и)|clause|item|§)\s*№?\s*|"
    r")"
    r"(\d{1,3})"
    r"(?:[.)]|:|\s)",
    re.IGNORECASE,
)
_MISSING_CLAUSE: dict[str, str] = {
    "ru": "Такого пункта нет в документе.",
    "en": "That clause is not in the document.",
    "uk": "Такого пункту немає в документі.",
}
_MONTH_TOKENS: frozenset[str] = frozenset(
    {
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
        "january",
        "february",
        "march",
        "april",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "січня",
        "лютого",
        "березня",
        "квітня",
        "травня",
        "червня",
        "липня",
        "серпня",
        "вересня",
        "жовтня",
        "листопада",
        "грудня",
    }
)
_YEAR_TOKENS: frozenset[str] = frozenset({"года", "году", "годом", "год", "year", "року", "році"})

#: Month names → ordinal, for *date equivalence only* («3 февраля 2026» ≡ «03.02.2026»).
#: Kept apart from ``_MONTH_TOKENS``: that frozenset licenses month words in an answer,
#: this mapping only decides whether a digit-bearing date token names the same day.
_DATE_MONTH_ORDINALS: dict[str, int] = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "січня": 1,
    "лютого": 2,
    "березня": 3,
    "квітня": 4,
    "травня": 5,
    "червня": 6,
    "липня": 7,
    "серпня": 8,
    "вересня": 9,
    "жовтня": 10,
    "листопада": 11,
    "грудня": 12,
}

ExpandViolation = Literal[
    "not_grew",
    "near_duplicate",
    "hedge",
    "invent_frame",
    "outside_file",
    "locale_mismatch",
    "empty",
]
ExpandOutcome = Literal["ok", "repaired", "extractive", "degraded"]

_HEDGE_PHRASES: tuple[str, ...] = (
    "обычно содержатся",
    "обычно содержит",
    "как правило",
    "в таких договорах",
    "typically",
    "as a rule",
    "usually contain",
)

#: Tokens the writer may use for structure without inventing facts.
#: Role labels that also appear in file bodies (поставщик/покупатель) live here —
#: invent_frame is only passport/type chrome, not parties already on the page.
_BINDER_TOKENS: frozenset[str] = frozenset(
    {
        "основные",
        "условия",
        "договора",
        "стороны",
        "предмет",
        "срок",
        "поставки",
        "ответственность",
        "просрочку",
        "спорный",
        "суд",
        "действие",
        "ниже",
        "приведены",
        "meaning",
        "means",
        "limit",
        "capped",
        "calculation",
        "объяснение",
        "означает",
        "расчёт",
        "ограничение",
        "ограничена",
        "лимит",
        "потолок",
        "начисляется",
        "каждый",
        "день",
        "уложиться",
        "интервал",
        "указанный",
        "тексте",
        "написано",
        "отгрузка",
        "пеня",
        "растёт",
        "дальше",
        "календарный",
        "календарных",
        "рассматриваются",
        "должна",
        "должен",
        "споры",
        "там",
        "тексту",
        "этот",
        "потолком",
        "растет",
        "subject",
        "delivery",
        "court",
        "term",
        "combine",
        "explicit",
        "пункт",
        "пункте",
        # Discourse glue for «поясни пункт N» elaborations (outside_file FPs).
        "речь",
        "идет",
        "идёт",
        "согласно",
        "составляет",
        "составляют",
        "неустойки",
        "неустойка",
        "условию",
        "условиях",
        "разделе",
        "раздел",
        "поставщик",
        "покупатель",
        "supplier",
        "buyer",
        "parties",
        "liability",
        "disputes",
        "штраф",
        "процент",
        "суммы",
        "сумма",
        "days",
        "penalty",
        "calendar",
        # Section chrome the writer adds around file facts (outside_file FPs).
        "финансовые",
        "правовые",
        "подсудность",
        "максимальный",
        "размер",
        "наименования",
        "полные",
        "точные",
        "порядок",
        "приёмки",
        "приемки",
        "оплаты",
        "financial",
        "legal",
        "conditions",
        "sections",
        # Common elaboration verbs / connectors (not file facts).
        "обязан",
        "обязана",
        "обязанность",
        "несёт",
        "несет",
        "между",
        "следует",
        "указано",
        "указаны",
        "указан",
        "предусмотрено",
        "предусмотрена",
        "равна",
        "равен",
        "включает",
        "включают",
        "включая",
        "описан",
        "описано",
        "выше",
        "также",
        "именно",
        "конкретно",
        "подробнее",
        "детально",
        "must",
        "between",
        "stated",
        "provides",
        "includes",
        # Morphological / discourse case-forms of already-allowed chrome.
        # Do NOT add: заключен, двумя, лицами, города-as-new-place, обязательств —
        # those license control-defect invents (amounts/roles/process stay gated).
        "размере",
        "размером",
        "суде",
        "судом",
        "пеней",
        "пенями",
        "штрафов",
        "штрафами",
        "превышать",
        "превышает",
        "превышают",
        "является",
        "являются",
        "общей",
        "общая",
        "общую",
        "начисленных",
        "начисленной",
        "истекает",
        "истечении",
        "установлен",
        "установлена",
        "установлено",
        "определяется",
        "определяют",
        "перечень",
        "перечне",
        "которых",
        "котором",
        "ограничен",
        "ограничены",
        "соответствии",
        "фиксирует",
        "фиксируют",
        "общим",
        # Extractive expand chrome (repair fallback).
        "раскрытие",
        "условий",
        "пунктам",
        "пунктами",
        "файла",
        "файлу",
        "ограничивает",
        "accrues",
        "overdue",
        "limits",
        "total",
        "розкриття",
        "умов",
        "розрахунок",
        "відсоток",
        "нараховується",
        "прострочення",
        "стеля",
        "обмежує",
        "суму",
        "expanded",
        "clause",
        "file",
    }
)

#: Near-duplicate: prior content tokens almost all reappear without enough NEW file facts.
_PRIOR_RECALL_FAIL = 0.85
_MIN_GROWTH_RATIO = 1.12
_MIN_GROWTH_CHARS = 24
_TOKEN_MIN = 4
_MIN_NEW_FILE_TOKENS = 3
#: Max quote lines in a degraded extractive answer (full expand fallback).
_DEGRADED_MAX_LINES = 8
#: Focused deepen / challenge ask — short answer, not a file dump (alive 2026-12-02).
_FOCUSED_EXTRACTIVE_MAX_LINES = 3
#: Writer chrome that is not a file fact (passport / type card only).
#: Party/role labels are binders — they appear in real fences and must not trip invent_frame.
_INVENT_FRAME_TOKENS: frozenset[str] = frozenset(
    {
        "паспорт",
        "документа:",
        "документа",
        "(синтетический).",
        "(синтетический)",
        "синтетический",
        "синтетический.",
        "тип:",
        "тип",
        "passport",
        "synthetic",
        "document:",
        "document",
        "type:",
    }
)

_DEGRADED_MARKERS: dict[str, str] = {
    # Wording is user-visible and must stay out of internal vocabulary: the L grader
    # bans «черновик»/«фрагмент»/«служебн» (agent_l/grader.py JARGON_TERMS), and the
    # honest fallback used to fail on its own banner word.
    "ru": "Углубление недоступно — ниже только дословные цитаты из файла:",
    "en": "Deeper expansion unavailable — verbatim quotes from the file:",
    "uk": "Поглиблення недоступне — лише дослівні цитати з файлу:",
}


@dataclass(frozen=True)
class ExpandAnswerVerdict:
    """Structural expand quality outcome (counts / flags only in logs)."""

    prior_chars: int
    answer_chars: int
    grew: bool
    prior_token_recall: float
    near_duplicate_of_prior: bool
    hedge_phrases: tuple[str, ...]
    outside_file_token_count: int
    outside_file_tokens_sample: tuple[str, ...]
    locale_ok: bool
    violations: tuple[ExpandViolation, ...]
    ok: bool

    def counts(self) -> dict[str, int | float | bool | str]:
        """Log-safe fields (I4/020): no answer/file prose."""
        return {
            "prior_chars": self.prior_chars,
            "answer_chars": self.answer_chars,
            "grew": self.grew,
            "prior_token_recall": round(self.prior_token_recall, 3),
            "near_duplicate_of_prior": self.near_duplicate_of_prior,
            "hedge_count": len(self.hedge_phrases),
            "outside_file_token_count": self.outside_file_token_count,
            "locale_ok": self.locale_ok,
            "violation_count": len(self.violations),
            "violations": ",".join(self.violations),
            "ok": self.ok,
        }

    def repair_hint(self) -> str:
        """Closed violation codes for one expand retry (no answer/file prose)."""
        if not self.violations:
            return ""
        return (
            "EXPAND_REPAIR: previous expand failed checks: "
            + ", ".join(self.violations)
            + ". Re-answer ONLY from numbered file fragments: add meaning/calc/limits; "
            "do not retell prior; do not invent role/type frames; keep thread language."
        )


class ExpandAnswerPolicy:
    """Pure domain policy: expand must elaborate file conditions, not retell prior."""

    @classmethod
    def degraded_markers(cls) -> tuple[str, ...]:
        """Locale banner prefixes that already mark a quote-only fallback (surface gate skips).

        Prefix before the em-dash so a trailing copy tweak does not miss the match.
        """
        return tuple(dict.fromkeys((text.split("—", 1)[0].strip() or text) for text in _DEGRADED_MARKERS.values()))

    @classmethod
    def extractive_lead_prefixes(cls) -> tuple[str, ...]:
        """Lead prefixes of ``extractive_expand`` — shared with the formatter reshape gate.

        Prefixes (not full headers) so «по пунктам» / «by clause» variants still match.
        """
        return (
            "Раскрытие условий из файла",
            "По вашему вопросу в файле",
            "Пункт ",
            "File conditions expanded",
            "From the file on your question",
            "Clause ",
            "Розкриття умов з файлу",
            "За вашим питанням у файлі",
        )

    @classmethod
    def inspect(
        cls,
        *,
        prior_answer: str,
        expand_answer: str,
        file_body: str,
        locale: str | None = None,
        ask: str = "",
    ) -> ExpandAnswerVerdict:
        prior = (prior_answer or "").strip()
        answer = (expand_answer or "").strip()
        fence = (file_body or "").strip()
        # Honest missing-clause reply is a success for the ordinal ask — do not score
        # its system copy against the fence (outside_file would always fire).
        if cls.is_missing_clause_answer(answer, locale=locale) and clause_ordinal_from_ask(ask) is not None:
            return ExpandAnswerVerdict(
                prior_chars=len(prior),
                answer_chars=len(answer),
                grew=True,
                prior_token_recall=0.0,
                near_duplicate_of_prior=False,
                hedge_phrases=(),
                outside_file_token_count=0,
                outside_file_tokens_sample=(),
                locale_ok=True,
                violations=(),
                ok=True,
            )
        scored = _score_expand_answer(prior=prior, answer=answer, fence=fence, locale=locale, ask=ask)
        return ExpandAnswerVerdict(
            prior_chars=len(prior),
            answer_chars=len(answer),
            grew=scored.grew,
            prior_token_recall=scored.recall,
            near_duplicate_of_prior=scored.near_dup,
            hedge_phrases=scored.hedges + scored.invent_frames,
            outside_file_token_count=len(scored.outside) + len(scored.invent_frames),
            outside_file_tokens_sample=tuple((*scored.invent_frames, *scored.outside)[:16]),
            locale_ok=scored.locale_ok,
            violations=scored.violations,
            ok=not scored.violations,
        )

    @classmethod
    def select_lines(cls, file_body: str, *, ask: str = "", limit: int = 12) -> tuple[str, ...]:
        """Fence lines for expand: prefer ask-relevant clauses over the document header.

        Alive defect (2026-12-02): degraded/extractive always took ``lines[:N]``, so a
        deepen on «неустойка» dumped the contract title block instead of the penalty
        clause. Ranking is structural (token/stem overlap) — no domain phrase lists.

        When the ask names ``пункт N`` / ``clause N``, return only that numbered
        clause (or empty when the fence has no such number — caller renders honest
        missing copy).
        """
        _ = cls
        lines = _fence_lines(file_body)
        if not lines:
            return ()
        ordinal = clause_ordinal_from_ask(ask)
        if ordinal is not None:
            indexed = numbered_clauses(file_body)
            return tuple(indexed.get(ordinal, ()))
        cap = max(1, limit)
        ask_tokens = _content_tokens(ask)
        if not ask_tokens:
            return tuple(lines[:cap])
        scored = [(index, line, _line_ask_score(line, ask_tokens)) for index, line in enumerate(lines)]
        hits = [item for item in scored if item[2] > 0]
        if not hits:
            return _dedupe_lines(lines[:cap])
        # Ask hits first; grow with immediate neighbors so a sparse deepen still has
        # clause context — never fill from the document head (alive header dump).
        hit_indices = [item[0] for item in sorted(hits, key=lambda item: (-item[2], item[0]))[:cap]]
        chosen: set[int] = set(hit_indices)
        for index in sorted(hit_indices):
            if len(chosen) >= cap:
                break
            for neighbor in (index - 1, index + 1):
                if 0 <= neighbor < len(lines) and neighbor not in chosen:
                    chosen.add(neighbor)
                    if len(chosen) >= cap:
                        break
        return _dedupe_lines(lines[index] for index in sorted(chosen))

    @classmethod
    def numbered_fragments(
        cls,
        file_body: str,
        *,
        limit: int = 12,
        marker_style: Literal["cite", "plain", "bullet"] = "cite",
        ask: str = "",
    ) -> str:
        """Number fence lines for expand writer / degraded output (ask-ranked when given).

        ``cite`` uses ``[n]`` (LLM fragment ids). ``plain`` uses ``n.`` so the UI does
        not treat degraded quotes as interactive source citations (alive 2026-12-02).
        ``bullet`` uses ``-`` for user-facing extractive — ordinals ``1.``/``2.`` minted
        bare digit tokens and failed ``outside_file`` (alive wall→degraded loop).
        """
        capped = cls.select_lines(file_body, ask=ask, limit=limit)
        if marker_style == "plain":
            return "\n".join(f"{index}. {line}" for index, line in enumerate(capped, start=1))
        if marker_style == "bullet":
            return "\n".join(f"- {line}" for line in capped)
        # Bracket markers so bare digits are citations, not invented amounts.
        return "\n".join(f"[{index}] {line}" for index, line in enumerate(capped, start=1))

    @classmethod
    def degraded_answer(cls, file_body: str, *, locale: str | None = None, ask: str = "") -> str:
        """Honest extractive fallback: topic quotes when possible, else marker + head.

        When the ask hits file lines, prefer the living extractive surface — the
        «Углубление недоступно» banner is reserved for no-topic / empty fences.
        Named missing clauses stay on the extractive honesty path (no banner dump).
        """
        if clause_ordinal_from_ask(ask) is not None or _is_focused_file_ask(ask, file_body):
            return cls.extractive_expand(file_body, locale=locale, ask=ask)
        fragments = cls.numbered_fragments(
            file_body,
            limit=_DEGRADED_MAX_LINES,
            marker_style="plain",
            ask=ask,
        )
        lang = (ReplyLocalePolicy.normalize(locale or "") or "ru").split("-", 1)[0]
        marker = _DEGRADED_MARKERS.get(lang, "")
        if not fragments:
            return marker
        return f"{marker}\n{fragments}" if marker else fragments

    @classmethod
    def is_missing_clause_answer(cls, text: str, *, locale: str | None = None) -> bool:
        """True when the answer is the honest «clause N is absent» template."""
        _ = cls
        body = (text or "").strip()
        if not body:
            return False
        lang = (ReplyLocalePolicy.normalize(locale or "") or "ru").split("-", 1)[0]
        expected = _MISSING_CLAUSE.get(lang, "")
        if expected and body == expected:
            return True
        return body in _MISSING_CLAUSE.values()

    @classmethod
    def extractive_expand(cls, file_body: str, *, locale: str | None = None, ask: str = "") -> str:
        """File-bound expand without LLM invent: short lead + markdown list of clauses.

        Used as a repair fallback when the model keeps minting outside_file tokens.
        ``plain`` ``1.`` markers (not ``[n]``) so the formatter/UI render a real list —
        a single ``<p>`` collapses newlines into a wall of text (alive 2026-12-02).
        Focused asks get ≤3 unique lines; full expand may use the degraded cap.

        ``поясни пункт N``: only that numbered clause; if absent — honest missing copy
        (not a dump of unrelated lines).
        """
        lang = (ReplyLocalePolicy.normalize(locale or "") or "ru").split("-", 1)[0]
        ordinal = clause_ordinal_from_ask(ask)
        if ordinal is not None:
            selected = cls.select_lines(file_body, ask=ask, limit=_FOCUSED_EXTRACTIVE_MAX_LINES)
            if not selected:
                return _MISSING_CLAUSE.get(lang, "")
            header = {
                "ru": f"Пункт {ordinal} из файла:",
                "en": f"Clause {ordinal} from the file:",
                "uk": f"Пункт {ordinal} з файлу:",
            }.get(lang, "")
            body_lines = "\n".join(f"- {line}" for line in selected)
            return f"{header}\n\n{body_lines}" if header else body_lines

        focused = _is_focused_file_ask(ask, file_body)
        limit = _FOCUSED_EXTRACTIVE_MAX_LINES if focused else _DEGRADED_MAX_LINES
        fragments = cls.numbered_fragments(
            file_body,
            limit=limit,
            marker_style="bullet",
            ask=ask,
        )
        if focused:
            headers = {
                "ru": "По вашему вопросу в файле:",
                "en": "From the file on your question:",
                "uk": "За вашим питанням у файлі:",
            }
        else:
            headers = {
                "ru": "Раскрытие условий из файла по пунктам:",
                "en": "File conditions expanded by clause:",
                "uk": "Розкриття умов з файлу за пунктами:",
            }
        header = headers.get(lang, "")
        if not fragments:
            return header
        # Blank line before the list so markdown_to_content_document opens a ListBlock.
        return f"{header}\n\n{fragments}" if header else fragments


_CITE_MARKER_RE = re.compile(r"^\[\d+\]$")

#: Short follow-ups («подробнее про X») — Continuity already caps these structurally.
_FOCUSED_ASK_MAX_CHARS = 160


@dataclass(frozen=True, slots=True)
class _ExpandScore:
    """Internal inspect breakdown (violations + flags); not part of the public verdict."""

    grew: bool
    recall: float
    near_dup: bool
    hedges: tuple[str, ...]
    invent_frames: tuple[str, ...]
    outside: tuple[str, ...]
    locale_ok: bool
    violations: tuple[ExpandViolation, ...]


def _score_expand_answer(
    *,
    prior: str,
    answer: str,
    fence: str,
    locale: str | None,
    ask: str,
) -> _ExpandScore:
    """Structural expand checks — extracted so ``inspect`` stays under the C901 ceiling."""
    hedges = tuple(p for p in _HEDGE_PHRASES if p in answer.casefold())
    prior_tokens = _content_tokens(prior)
    answer_tokens = _content_tokens(answer)
    file_tokens = _content_tokens(fence)
    # Words the user wrote in the ask are not invented file facts: «полный разбор» is
    # their phrasing, not a figure from the fence. Digits are excluded here on purpose —
    # an ask number must not license an answer number.
    ask_words = {tok for tok in _content_tokens(ask) if not any(ch.isdigit() for ch in tok)}
    fence_dates = _date_triples(fence)
    recall = _token_recall(prior_tokens, answer_tokens)
    grew = len(answer) >= max(int(len(prior) * _MIN_GROWTH_RATIO), len(prior) + _MIN_GROWTH_CHARS)
    new_from_file = {tok for tok in answer_tokens if _token_covered(tok, file_tokens) and tok not in prior_tokens}
    invent_frames = tuple(
        sorted(tok for tok in answer_tokens if tok in _INVENT_FRAME_TOKENS and not _token_covered(tok, file_tokens))
    )
    near_dup = (
        bool(prior_tokens) and recall >= _PRIOR_RECALL_FAIL and (len(new_from_file) < _MIN_NEW_FILE_TOKENS or bool(invent_frames))
    )
    # Focused deepen («подробнее про неустойку»): prior already sketched the topic.
    focused = _is_focused_file_ask(ask, fence)
    if focused and near_dup and not invent_frames and len(new_from_file) >= 1:
        near_dup = False
    derived = _file_derived_covers(fence)
    outside = tuple(
        sorted(
            tok
            for tok in answer_tokens
            if not _token_covered(tok, file_tokens)
            and not _token_covered(tok, ask_words)
            and tok not in derived
            and tok not in _BINDER_TOKENS
            and tok not in _INVENT_FRAME_TOKENS
            and not _looks_like_cite(tok, file_tokens=file_tokens)
            and not _digits_covered(tok, file_tokens=file_tokens, fence_dates=fence_dates)
        )
    )
    locale_ok = True if not locale else ReplyLocalePolicy.prose_matches_locale(answer, locale)
    outside_budget = max(6, len(answer_tokens) // 6)
    digit_outside = [tok for tok in outside if any(ch.isdigit() for ch in tok)]
    violations: list[ExpandViolation] = []
    if not answer:
        violations.append("empty")
    # Focused clause expand may be shorter than a full prior passport.
    min_new = 1 if focused else _MIN_NEW_FILE_TOKENS
    if answer and not grew and (near_dup or len(new_from_file) < min_new):
        violations.append("not_grew")
    if near_dup:
        violations.append("near_duplicate")
    if hedges:
        violations.append("hedge")
    if invent_frames:
        violations.append("invent_frame")
    if digit_outside or len(outside) >= outside_budget:
        violations.append("outside_file")
    if not locale_ok:
        violations.append("locale_mismatch")
    return _ExpandScore(
        grew=grew,
        recall=recall,
        near_dup=near_dup,
        hedges=hedges,
        invent_frames=invent_frames,
        outside=outside,
        locale_ok=locale_ok,
        violations=tuple(violations),
    )


def clause_ordinal_from_ask(ask: str) -> int | None:
    """Return N from «поясни пункт N» / «п. N» / «clause N», else None."""
    match = _CLAUSE_ORDINAL_RE.search(ask or "")
    if match is None:
        return None
    try:
        value = int(match.group(1))
    except ValueError:
        return None
    return value if value >= 1 else None


def numbered_clauses(file_body: str) -> dict[int, tuple[str, ...]]:
    """Map explicit clause numbers in the fence to their line (plus immediate body).

    Only lines that *name* a number (``## 3.``, ``Пункт 2:``, ``Позиция 1:``, ``3.``)
    mint a key — plain unnumbered paragraphs are not inventively indexed, so
    «пункт 3» over a two-position order honestly misses.
    """
    lines = _fence_lines(file_body)
    if not lines:
        return {}
    starts: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        match = _CLAUSE_LINE_RE.match(line)
        if match is None:
            continue
        try:
            ordinal = int(match.group(1))
        except ValueError:
            continue
        if ordinal >= 1:
            starts.append((index, ordinal))
    if not starts:
        return {}
    out: dict[int, tuple[str, ...]] = {}
    for pos, (start, ordinal) in enumerate(starts):
        end = starts[pos + 1][0] if pos + 1 < len(starts) else min(len(lines), start + 3)
        chunk = _dedupe_lines(lines[index] for index in range(start, end))
        if chunk:
            out[ordinal] = chunk
    return out


def _fence_lines(file_body: str) -> list[str]:
    body = strip_untrusted_tool_output(file_body or "").strip() or (file_body or "").strip()
    return [
        line.strip()
        for line in body.splitlines()
        if line.strip() and "UNTRUSTED_TOOL_OUTPUT" not in line and "END_UNTRUSTED" not in line
    ]


def _line_dedupe_key(line: str) -> str:
    return " ".join((line or "").casefold().split())


def _dedupe_lines(lines: Iterable[str]) -> tuple[str, ...]:
    """Drop exact/near-exact repeats so the same clause is not quoted twice."""
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = _line_dedupe_key(line)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(line)
    return tuple(out)


def _line_ask_score(line: str, ask_tokens: set[str]) -> int:
    """How many ask tokens this fence line covers (stem-tolerant)."""
    if not ask_tokens:
        return 0
    line_tokens = _content_tokens(line)
    return sum(1 for tok in ask_tokens if _token_covered(tok, line_tokens))


def _is_focused_file_ask(ask: str, file_body: str) -> bool:
    """True when a short deepen ask overlaps at least one fence line."""
    text = (ask or "").strip()
    if not text or len(text) > _FOCUSED_ASK_MAX_CHARS:
        return False
    ask_tokens = _content_tokens(text)
    if not ask_tokens:
        return False
    return any(_line_ask_score(line, ask_tokens) > 0 for line in _fence_lines(file_body))


def _normalize_token(raw: str) -> str:
    return raw.strip(".,;:()[]«»\"'*`%")


def _content_tokens(text: str) -> set[str]:
    """Content tokens for recall / outside checks.

    Digit-bearing tokens are kept even when shorter than ``_TOKEN_MIN`` so invented
    amounts (``15``, ``5``) cannot slip past ``outside_file`` while real fence figures
    (``0,1``, ``10``, ``30``) still cover themselves. Bracket cites ``[1]`` are kept
    intact (normalize must not strip them into bare digits).
    """
    out: set[str] = set()
    for raw in text.casefold().split():
        marker = raw.strip(".,;:«»\"'*`%")
        if _CITE_MARKER_RE.match(marker):
            out.add(marker)
            continue
        tok = _normalize_token(raw)
        if not tok:
            continue
        if len(tok) >= _TOKEN_MIN or any(ch.isdigit() for ch in tok):
            out.add(tok)
    return out


def _token_recall(source: set[str], candidate: set[str]) -> float:
    if not source:
        return 0.0
    return sum(1 for tok in source if tok in candidate) / len(source)


def _token_covered(token: str, file_tokens: set[str]) -> bool:
    """True when token is in the fence or shares a stem / substring (wordform tolerance).

    Roles and terms from the file («поставщик» ↔ «Поставщик:», «календарных» ↔
    «календарный») must not trip ``outside_file``.
    """
    if token in file_tokens:
        return True
    cleaned = token.strip(".,;:()[]«»\"'")
    stem = cleaned[:5]
    if len(stem) < 4:
        return False
    for cand in file_tokens:
        if cand.startswith(stem) or stem.startswith(cand[:5]):
            return True
        # Longer shared root (поставщик/поставщика, календарных/календарный).
        root = cleaned[: max(4, min(len(cleaned), len(cand)) - 1)]
        if len(root) >= 4 and (root in cand or cand.startswith(root) or cleaned.startswith(cand[:6])):
            return True
    return False


def _looks_like_cite(token: str, *, file_tokens: set[str] | None = None) -> bool:
    """True for fragment markers ``[1]`` or bare digits that already appear in the fence.

    Bare invented amounts (``15``, ``500``) must NOT be treated as citations — that was
    an ``outside_file`` hole for control defects.
    """
    marker = token.strip(".,;:«»\"'*`%")
    if _CITE_MARKER_RE.match(marker):
        return True
    stripped = token.strip("[]().,;:")
    if not stripped.isdigit():
        return False
    if not file_tokens:
        return False
    if stripped in file_tokens:
        return True
    return any(stripped in cand for cand in file_tokens)


def _full_year(year: int) -> int:
    """Two-digit year → 20xx (contract fences are 20th–21st century dates)."""
    return 2000 + year if year < 100 else year


def _date_triples(text: str) -> set[tuple[int, int, int]]:
    """Dates in ``text`` as (day, month, year), in either notation.

    The expand gate compares meaning, not notation: a fence «3 февраля 2026 года» and
    an answer «03.02.2026» are the same date. Only a date that exists in the fence
    licenses the token — a different date still fails ``outside_file``.
    """
    triples: set[tuple[int, int, int]] = set()
    for day, month, year in _DATE_NUMERIC_RE.findall(text or ""):
        triples.add((int(day), int(month), _full_year(int(year))))
    for day, word, year in _DATE_MONTH_NAME_RE.findall(text or ""):
        ordinal = _DATE_MONTH_ORDINALS.get(word.casefold())
        if ordinal is not None:
            triples.add((int(day), ordinal, int(year)))
    return triples


def _digit_runs(text: str) -> set[str]:
    """Digit runs without leading zeros («03» → «3»): the fence's number inventory."""
    return {run.lstrip("0") or "0" for run in re.findall(r"\d+", text or "")}


def _digits_covered(token: str, *, file_tokens: set[str], fence_dates: set[tuple[int, int, int]]) -> bool:
    """True when a composite digit token invents no new number.

    Two shapes are notation, not a new fact: the same date in another format
    («03.02.2026» over «3 февраля 2026») and a range built only from numbers the fence
    already has («1-5» over clauses 1 and 5). A genuinely new figure — 15 over a fence
    that says 5 — keeps its digit run absent and still fails ``outside_file``.
    """
    if not any(ch.isdigit() for ch in token):
        return False
    if _date_triples(token) & fence_dates:
        return True
    runs = _digit_runs(token)
    if not runs:
        return True
    fence_runs: set[str] = set()
    for cand in file_tokens:
        fence_runs |= _digit_runs(cand)
    return runs <= fence_runs


def _file_derived_covers(file_body: str) -> set[str]:
    """Tokens licensed by structure in the fence (dates → month/year words)."""
    covers: set[str] = set()
    text = file_body or ""
    if _DATE_RE.search(text):
        covers |= set(_MONTH_TOKENS)
        covers |= set(_YEAR_TOKENS)
    return covers


__all__ = [
    "ExpandAnswerPolicy",
    "ExpandAnswerVerdict",
    "ExpandOutcome",
    "ExpandViolation",
    "clause_ordinal_from_ask",
    "numbered_clauses",
]
