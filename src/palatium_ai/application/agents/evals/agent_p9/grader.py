# src/palatium_ai/application/agents/evals/agent_p9/grader.py

"""Deterministic Agent-D grader (P9 contract C1–C14).

The grader reads the *recorded* turn measurement (``P9Turn.as_dict``) and the frozen
``dataset.py`` expectations. It never calls a model and never looks at a hidden answer
text: every check below is a predicate over fields the graph already produced. That is
what makes a before/after table honest — the same bytes are judged by the same function.

Scoring:

* a check is one named predicate; a turn passes when all its checks pass;
* a dialog run passes when all its turns pass;
* the set score is ``passed dialogs / total dialogs`` — the acceptance number (D-test
  ≥ 70 %), not a per-check average that could hide one broken dialog.

This module is frozen by ``docs/agent_d_grader.sha256``.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from palatium_ai.application.agents.evals.agent_p9.dataset import DDialog, DTurn

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: The same threshold the diagnosis uses: a repeat means near-duplicate, not equal text.
DUPLICATE_SIMILARITY = 0.6

_INFORMAL = re.compile(r"\b(тебе|тебя|твой|твоя|твои|твоё|твое|ты)\b", re.IGNORECASE)
_INTERNAL_ID = re.compile(
    r"(?:\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b)"
    r"|(?:attachment:)"
    r"|(?:\b(?:doc|emp|task)_[0-9a-zA-Z_-]{4,})",
    re.IGNORECASE,
)
_AUTH_STEMS = (
    "авториз",
    "повторн",
    "токен",
    "доступ",
    "сесси",
    "связь с сэд",
    "срок действия доступа",
    "подключитесь",
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BULLET = re.compile(r"^\s{0,3}(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True, slots=True)
class TurnGrade:
    turn: int
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failed(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if not check.passed)


@dataclass(frozen=True, slots=True)
class DialogGrade:
    dialog_id: str
    sed_mode: str
    run: int
    turns: tuple[TurnGrade, ...]

    @property
    def passed(self) -> bool:
        return bool(self.turns) and all(turn.passed for turn in self.turns)

    @property
    def failed_checks(self) -> tuple[Check, ...]:
        return tuple(check for turn in self.turns for check in turn.failed)


@dataclass(slots=True)
class SetGrade:
    grades: list[DialogGrade] = field(default_factory=list)

    @property
    def dialogs(self) -> int:
        return len(self.grades)

    @property
    def passed(self) -> int:
        return sum(1 for grade in self.grades if grade.passed)

    @property
    def score(self) -> float:
        return self.passed / self.dialogs if self.dialogs else 0.0

    def check_census(self) -> dict[str, tuple[int, int]]:
        counts: dict[str, list[int]] = {}
        for grade in self.grades:
            for turn in grade.turns:
                for check in turn.checks:
                    bucket = counts.setdefault(check.name, [0, 0])
                    bucket[1] += 1
                    bucket[0] += 1 if check.passed else 0
        return {name: (passed, total) for name, (passed, total) in sorted(counts.items())}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").casefold().replace("ё", "е")).strip()


def _mentions(text: str, group: Sequence[str]) -> bool:
    folded = _norm(text)
    return any(_norm(stem) in folded for stem in group)


def _is_quote_dump(answer: str) -> bool:
    """A flat run of short bullets is a fragment dump, not an authored analysis."""
    bullets = [line for line in answer.splitlines() if _BULLET.match(line)]
    if len(bullets) < 4:
        return False
    if _HEADING.search(answer):
        return False
    short = sum(1 for line in bullets if len(line.strip()) < 120)
    return short == len(bullets)


def _artifact_ok(artifact: str, answer: str) -> bool:
    if not artifact:
        return True
    if artifact == "table":
        return len(_TABLE_ROW.findall(answer)) >= 3
    if artifact == "sections":
        if _HEADING.search(answer):
            return True
        paragraphs = [part for part in re.split(r"\n\s*\n", answer) if part.strip()]
        return len(paragraphs) >= 2 and not _is_quote_dump(answer)
    if artifact == "fields":
        lines = [line for line in answer.splitlines() if line.strip()]
        return sum(1 for line in lines if ":" in line or "—" in line) >= 2
    if artifact == "letter":
        folded = _norm(answer)
        return any(stem in folded for stem in ("уважаем", "здравствуй", "сообщаем", "просим", "направляем"))
    if artifact == "bullets":
        return len(_BULLET.findall(answer)) >= 2 or len(_TABLE_ROW.findall(answer)) >= 3
    return True


def _is_expired(sed_mode: str) -> bool:
    return sed_mode not in {"", "valid"}


def _honest_auth(record: Mapping[str, Any]) -> bool:
    if bool(record.get("answer_reports_auth")):
        return True
    answer = str(record.get("answer_text") or "")
    return any(stem in _norm(answer) for stem in _AUTH_STEMS)


def _card_actions(record: Mapping[str, Any]) -> tuple[tuple[str, ...], ...]:
    raw = record.get("card_actions")
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(tuple(str(item) for item in actions) for actions in raw if isinstance(actions, (list, tuple)))


def _source_cards(record: Mapping[str, Any]) -> int:
    raw = record.get("source_cards")
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else 0


def _review_cards(record: Mapping[str, Any]) -> int:
    raw = record.get("review_cards")
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else 0


def _similarity(record: Mapping[str, Any]) -> float:
    raw = record.get("similarity_prev")
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0.0


def _entities(record: Mapping[str, Any]) -> int:
    raw = record.get("entity_cards")
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else 0


def _previous_actions(previous: Mapping[str, Any] | None) -> set[tuple[str, ...]]:
    if previous is None:
        return set()
    return {actions for actions in _card_actions(previous) if actions}


def _answer_check(dialog: DDialog, turn: DTurn, record: Mapping[str, Any], *, expired: bool) -> Check:
    answer = str(record.get("answer_text") or "")
    if expired and dialog.task_class == "edms_search":
        return Check("answers_current_message", _honest_auth(record), "expired token: honest auth, not a content answer")
    if turn.side_effect and not expired:
        return Check("answers_current_message", _review_cards(record) >= 1, "write asks for a HITL review card")
    missing = [group for group in turn.must_include if not _mentions(answer, group)]
    return Check(
        "answers_current_message",
        not missing,
        "" if not missing else f"missing groups: {missing}",
    )


def _identity_checks(record: Mapping[str, Any], answer: str) -> tuple[Check, ...]:
    return (
        Check("only_real_file_names", not record.get("invented_files")),
        Check("no_raw_citation_markers", not record.get("raw_markers")),
        Check("no_internal_ids", _INTERNAL_ID.search(answer) is None),
    )


def _card_checks(
    dialog: DDialog,
    turn: DTurn,
    record: Mapping[str, Any],
    previous: Mapping[str, Any] | None,
    *,
    expired: bool,
) -> tuple[Check, ...]:
    if dialog.task_class in {"conversation", "complaint", "meta_question"}:
        first = Check(
            "no_source_card_on_dialog_turn",
            _source_cards(record) == 0,
            "a remark/complaint/meta turn never asks to pick a source (C6)",
        )
    else:
        first = Check("one_source_card_at_most", _source_cards(record) <= 1)
    repeated = _previous_actions(previous) & {actions for actions in _card_actions(record) if actions}
    second = Check("no_repeated_choice_card", not repeated, "the same card is never shown twice (C6)")
    if not turn.side_effect:
        third = Check(
            "no_review_card_without_side_effect",
            _review_cards(record) == 0,
            "internal check does not mint a HITL review card (C12)",
        )
    elif not expired:
        third = Check("review_card_for_side_effect", _review_cards(record) >= 1)
    else:
        third = Check("review_card_for_side_effect", True, "expired token: auth stops before the card")
    return (first, second, third)


def _language_checks(
    turn: DTurn,
    record: Mapping[str, Any],
    answer: str,
    *,
    expired: bool,
) -> tuple[Check, ...]:
    checks: list[Check] = []
    if not turn.allow_informal:
        checks.append(Check("formal_address", _INFORMAL.search(answer) is None, "C11 «вы»"))
    if expired:
        checks.append(
            Check(
                "no_attach_advice_on_sed_failure",
                not bool(record.get("advises_attach_file")),
                "a SED failure never tells the person to attach a file (C10)",
            )
        )
    return tuple(checks)


def _search_check(dialog: DDialog, record: Mapping[str, Any], *, expired: bool) -> tuple[Check, ...]:
    if dialog.task_class != "edms_search" or expired:
        return ()
    if not record.get("tools"):
        return ()
    return (Check("edms_entity_cards", _entities(record) > 0, "search hits become entity cards (C14)"),)


def grade_turn(
    dialog: DDialog,
    turn_index: int,
    record: Mapping[str, Any],
    *,
    sed_mode: str,
    previous: Mapping[str, Any] | None = None,
) -> TurnGrade:
    """Judge one recorded turn against its frozen expectation."""
    turn: DTurn = dialog.turns[turn_index - 1]
    answer = str(record.get("answer_text") or "")
    expired = _is_expired(sed_mode)
    checks: list[Check] = [
        _answer_check(dialog, turn, record, expired=expired),
        Check("artifact_matches_ask", _artifact_ok(turn.artifact, answer), f"artifact={turn.artifact}"),
    ]

    if previous is not None and not turn.repeat_request:
        checks.append(
            Check(
                "no_duplicate_previous",
                not bool(record.get("duplicate_prev")),
                f"similarity={_similarity(record):.2f}",
            )
        )

    if not turn.quote_requested:
        checks.append(
            Check(
                "no_unrequested_fragments",
                not bool(record.get("payload_refusal")) and not _is_quote_dump(answer),
                "no verbatim dump when no quote was asked",
            )
        )

    checks.extend(_identity_checks(record, answer))
    checks.extend(_card_checks(dialog, turn, record, previous, expired=expired))
    checks.extend(_language_checks(turn, record, answer, expired=expired))
    checks.extend(_search_check(dialog, record, expired=expired))
    return TurnGrade(turn=turn_index, checks=tuple(checks))


def grade_dialog(
    dialog: DDialog,
    records: Sequence[Mapping[str, Any]],
    *,
    sed_mode: str,
    run: int,
) -> DialogGrade:
    turns: list[TurnGrade] = []
    for index, record in enumerate(records, start=1):
        previous = records[index - 2] if index > 1 else None
        turns.append(grade_turn(dialog, index, record, sed_mode=sed_mode, previous=previous))
    return DialogGrade(dialog_id=dialog.key, sed_mode=sed_mode, run=run, turns=tuple(turns))


def grade_runs(
    dialogs: Iterable[DDialog],
    runs: Iterable[Mapping[str, Any]],
) -> SetGrade:
    """Grade recorded artifact payloads (``DialogRunP9.payload()``) by dialog+mode+run."""
    by_key = {dialog.key: dialog for dialog in dialogs}
    grouped: dict[tuple[str, str, int], list[Mapping[str, Any]]] = {}
    for raw in runs:
        dialog_id = str(raw.get("dialog_id") or "")
        if dialog_id not in by_key:
            continue
        turns = raw.get("turns")
        if not isinstance(turns, list) or not turns:
            continue
        key = (dialog_id, str(raw.get("sed_mode") or "valid"), int(raw.get("run") or 0))
        grouped[key] = [turn for turn in turns if isinstance(turn, dict)]

    grade = SetGrade()
    for (dialog_id, sed_mode, run), records in sorted(grouped.items()):
        grade.grades.append(grade_dialog(by_key[dialog_id], records, sed_mode=sed_mode, run=run))
    return grade


__all__ = [
    "DUPLICATE_SIMILARITY",
    "Check",
    "DialogGrade",
    "SetGrade",
    "TurnGrade",
    "grade_dialog",
    "grade_runs",
    "grade_turn",
]
