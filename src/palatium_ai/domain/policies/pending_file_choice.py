# src/palatium_ai/domain/policies/pending_file_choice.py

"""Free-text answer to an open file-choice card (020, 055, 070).

The card asks «какой из этих файлов?» and offers buttons. A user may answer with words
instead of a click («второй», «СФОТ_Банки», «файл про иван чай»). Without this policy
those words reached the ordinary resolver, which re-ran the *same* ambiguity — the card
came back, the answer was discarded, and the turn ended in prose (2026-11-23 screenshot 3).

Two rules keep the answer honest:

* Only the files **the card displayed**, in the order it displayed them, can be picked.
  The order is the numbering the user saw (``filesel_1`` … ``filesel_n``), so «второй»
  is a fact about the screen, not a guess about intent.
* No evidence, no pick. Text that names one file, or is *just* an ordinal, resolves;
  anything else expires the pending question and the turn runs its normal fail-closed
  path. Positional words elsewhere in a sentence («за 3 минуты») are not a pick —
  every token must be an ordinal or a known filler (see ``_FILLER_TOKENS``).

The policy is pure: candidates come from the owner-scoped repository, the text is the
user's own words, and nothing here reads a store or calls a model.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from palatium_ai.domain.hitl.file_choice import PendingFileChoice
from palatium_ai.domain.policies.file_reference import FileRefCandidate, FileReferencePolicy

#: Why the pick was accepted — logged and carried on the resolution (no user text).
PendingChoiceReason = Literal["pending_choice_name", "pending_choice_ordinal", "pending_choice_content"]

#: Ordinal forms a user may answer with, keyed by 1-based position. Russian adjectives
#: agree with the noun's gender («файл» → второй, «картинка» → вторая), so every gender
#: used by a file noun is present; adding a form is how a new phrasing becomes legal.
_ORDINAL_FORMS: Final[dict[str, int]] = {
    "первый": 1,
    "первая": 1,
    "первое": 1,
    "first": 1,
    "второй": 2,
    "вторая": 2,
    "второе": 2,
    "second": 2,
    "третий": 3,
    "третья": 3,
    "третье": 3,
    "third": 3,
    "четвёртый": 4,
    "четвертый": 4,
    "четвёртая": 4,
    "четвертая": 4,
    "четвёртое": 4,
    "четвертое": 4,
    "fourth": 4,
    "пятый": 5,
    "пятая": 5,
    "пятое": 5,
    "fifth": 5,
    "шестой": 6,
    "шестая": 6,
    "шестое": 6,
    "sixth": 6,
    "седьмой": 7,
    "седьмая": 7,
    "седьмое": 7,
    "seventh": 7,
    "восьмой": 8,
    "восьмая": 8,
    "восьмое": 8,
    "eighth": 8,
}
#: «последний» is relative to the card, which is the only list the user can see.
_LAST_FORMS: Final[frozenset[str]] = frozenset({"последний", "последняя", "последнее", "last"})
#: Words that may accompany an ordinal without changing which file is meant. A word
#: outside this set makes the sentence *about something else* (fail-closed, 020).
_FILLER_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "файл",
        "файла",
        "файлом",
        "файлы",
        "документ",
        "документа",
        "документом",
        "вариант",
        "варианта",
        "картинка",
        "картинку",
        "картинки",
        "изображение",
        "изображения",
        "этот",
        "эта",
        "это",
        "тот",
        "та",
        "то",
        "мне",
        "нужен",
        "нужна",
        "нужно",
        "дай",
        "дайте",
        "открой",
        "откройте",
        "перечитай",
        "перечитайте",
        "прочитай",
        "прочитайте",
        "возьми",
        "возьмите",
        "используй",
        "используйте",
        "выбери",
        "выберите",
        "выбираю",
        "пожалуйста",
        "да",
        "the",
        "file",
        "one",
        "please",
        "use",
        "pick",
    }
)
#: Punctuation trimmed from a token before it is read as an answer word.
_TRIM = " \t.,;:!?()[]{}«»\"'`-—–"


def _ordinal_index(token: str, count: int) -> int | None:
    """0-based position named by one token; ``None`` when the token names none.

    An out-of-range ordinal («девятый» with two options) also yields ``None``: the
    caller then refuses the token as a non-filler word, so an answer about a third file
    cannot silently become the second.
    """
    ordinal = _ORDINAL_FORMS.get(token)
    if ordinal is None and token in _LAST_FORMS:
        ordinal = count
    if ordinal is not None:
        return ordinal - 1 if 1 <= ordinal <= count else None
    if token.isdigit():
        value = int(token)
        return value - 1 if 1 <= value <= count else None
    return None


class PendingChoicePick(BaseModel):
    """One candidate the user's words selected, plus the evidence kind."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate: FileRefCandidate
    reason: PendingChoiceReason


class PendingFileChoicePolicy:
    """Pure: open card's options + user's words → at most one picked file."""

    @staticmethod
    def position(user_text: str, *, count: int) -> int | None:
        """0-based position the user pointed at, or ``None`` when they did not point.

        Strict on purpose: an ordinal only counts when *every other* token is filler.
        «перечитай второй файл» → 1; «за 3 минуты» → ``None``; «второй раз объясни
        правило» → ``None`` (an ordinal in a sentence is not a choice).
        """
        if count < 1:
            return None
        tokens = [token for token in (raw.strip(_TRIM) for raw in user_text.casefold().split()) if token]
        if not tokens:
            return None
        found: list[int] = []
        for token in tokens:
            index = _ordinal_index(token, count)
            if index is not None:
                found.append(index)
                continue
            if token not in _FILLER_TOKENS:
                return None
        if len(found) != 1:
            # «первый и второй» is not one answer: refuse instead of picking a side.
            return None
        return found[0]

    @staticmethod
    def select(
        choice: PendingFileChoice,
        candidates: tuple[FileRefCandidate, ...],
        *,
        user_text: str,
    ) -> PendingChoicePick | None:
        """Pick one of the card's own candidates from the user's words (or nothing).

        ``candidates`` must already be restricted to ``choice.names`` and ordered the
        way the card displayed them; content matching needs ``search_text`` (the
        resolver loads previews), name and ordinal matching do not.
        """
        if len(candidates) < 2:
            # The card offered at least two files; a narrower set means rows are gone
            # and any pick would be about a screen the user can no longer see.
            return None
        by_name = FileReferencePolicy.match_names(candidates, hint_text=user_text)
        if len(by_name) == 1:
            return PendingChoicePick(candidate=by_name[0], reason="pending_choice_name")
        index = PendingFileChoicePolicy.position(user_text, count=len(candidates))
        if index is not None:
            return PendingChoicePick(candidate=candidates[index], reason="pending_choice_ordinal")
        by_content = FileReferencePolicy.match_content(candidates, hint_text=user_text)
        if len(by_content) == 1:
            return PendingChoicePick(candidate=by_content[0], reason="pending_choice_content")
        return None


__all__ = ["PendingChoicePick", "PendingChoiceReason", "PendingFileChoicePolicy"]
