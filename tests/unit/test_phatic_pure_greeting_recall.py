"""Pure-greeting recall vs question false-positive rate (alive measurement gate).

Two rates, reported separately:

* recall on ≥30 *pure* greetings / thanks / slang / typos / mix — closed-class hit rate;
* false-positive rate on question turns — must stay 0 (no contentful ask treated as phatic).

Holdout corpus lives elsewhere and must not edit ``_PHATIC_TOKENS`` when measured.
"""

from __future__ import annotations

from dataclasses import dataclass

from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy


@dataclass(frozen=True)
class _Utterance:
    text: str
    kind: str  #: greeting | thanks | slang | typo | mix | question


#: ≥30 pure social lines (no file/content ask). Includes slang the closed class may miss.
_PURE: tuple[_Utterance, ...] = (
    _Utterance("привет", "greeting"),
    _Utterance("приветик", "greeting"),
    _Utterance("здравствуйте", "greeting"),
    _Utterance("здравствуй", "greeting"),
    _Utterance("доброе утро", "greeting"),
    _Utterance("добрый день", "greeting"),
    _Utterance("добрый вечер", "greeting"),
    _Utterance("пока", "greeting"),
    _Utterance("hi", "greeting"),
    _Utterance("hello", "greeting"),
    _Utterance("hey", "greeting"),
    _Utterance("хай", "greeting"),
    _Utterance("салют", "greeting"),
    _Utterance("bye", "greeting"),
    _Utterance("goodbye", "greeting"),
    _Utterance("спасибо", "thanks"),
    _Utterance("благодарю", "thanks"),
    _Utterance("спс", "thanks"),
    _Utterance("thanks", "thanks"),
    _Utterance("thank you", "thanks"),
    _Utterance("thx", "thanks"),
    _Utterance("ок", "thanks"),
    _Utterance("okay", "thanks"),
    _Utterance("хорошо", "thanks"),
    _Utterance("понял", "thanks"),
    _Utterance("ага", "thanks"),
    _Utterance("угу", "thanks"),
    _Utterance("ку", "slang"),
    _Utterance("здарова", "slang"),
    _Utterance("спсб", "slang"),
    _Utterance("прив", "slang"),
    _Utterance("йо", "slang"),
    _Utterance("qq", "slang"),
    _Utterance("привет hi", "mix"),
    _Utterance("hi спасибо", "mix"),
    _Utterance("thanks пока", "mix"),
    _Utterance("привёт", "typo"),
    _Utterance("спсибо", "typo"),
    _Utterance("helllo", "typo"),
    _Utterance("окэй", "typo"),
)

#: Question / contentful lines — false-phatic must be empty.
_QUESTIONS: tuple[_Utterance, ...] = (
    _Utterance("привет, а что в файле?", "question"),
    _Utterance("hi, what's in the file?", "question"),
    _Utterance("спасибо, а срок?", "question"),
    _Utterance("ку, покажи договор", "question"),
    _Utterance("здарова, сравни файлы", "question"),
    _Utterance("спсб а реквизиты?", "question"),
    _Utterance("ок, а срок поставки?", "question"),
    _Utterance("thanks, now as a table", "question"),
    _Utterance("привет что такое СЭД?", "question"),
    _Utterance("how are you about the contract?", "question"),
)


def test_pure_greeting_corpus_size() -> None:
    assert len(_PURE) >= 30
    kinds = {row.kind for row in _PURE}
    assert {"greeting", "thanks", "slang", "typo", "mix"} <= kinds


def test_pure_greeting_recall_table() -> None:
    """Report recall = recognized / total on pure lines (measurement, not a 100% ratchet)."""
    rows: list[tuple[str, str, bool]] = []
    hits = 0
    for row in _PURE:
        got = ExtractAdmissionPolicy.is_phatic_only(row.text)
        rows.append((row.kind, row.text, got))
        if got:
            hits += 1
    recall = hits / len(_PURE)
    # Table for the sprint report (kind | text | recognized).
    assert len(rows) == len(_PURE)
    assert 0.0 <= recall <= 1.0
    # Closed class already covers canonical greetings; slang/typos may miss — keep honest.
    assert recall >= 0.5, f"pure-greeting recall collapsed: {recall:.2%} rows={rows}"


def test_question_false_positive_rate_is_zero() -> None:
    """Separate gate: no question turn may enter the phatic class."""
    assert len(_QUESTIONS) >= 8
    false_positives = [row.text for row in _QUESTIONS if ExtractAdmissionPolicy.is_phatic_only(row.text)]
    assert false_positives == []
    table = [(row.text, ExtractAdmissionPolicy.is_phatic_only(row.text)) for row in _QUESTIONS]
    assert all(phatic is False for _, phatic in table)
