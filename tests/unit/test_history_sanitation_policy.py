"""Реестр санации: точная строка, не подстрока, плюс единица удаления (SPEC-003 §11 Q1).

Гейт, который эти тесты держат: «почистить историю по подстроке» нельзя протащить ни через
реестр, ни через маркер. Подстрока «Геннадий» вычистила бы «позвони Геннадию» — слова, которые
пользователь действительно сказал, — поэтому совпадение проверяется по всей реплике целиком.

Второй гейт — единица удаления. Тестовая фикстура удаляется парой: вопрос **и следующий ответ
ассистента**. Иначе в треде остаётся ответ без вопроса, и диалог читается как «ассистент
заговорил сам» (I5). Неполная пара не удаляется вовсе и уходит в ``suspect``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from pydantic import ValidationError

from palatium_ai.domain.memory.turns import DialogRole, DialogTurn
from palatium_ai.domain.policies.history_sanitation import (
    HistorySanitationPolicy,
    SanitationDecision,
    SanitationEntry,
    SanitationRegistry,
    sha256_text,
    verify_post_sanitation,
)

_TEST_PROMPT = "Проанализируй рынок электромобилей и сделай вывод по трём сегментам"
_FACT_AS_USER = "User prefers to be addressed as Gennady"


def _turn(content: str, *, seq: int = 0, role: DialogRole = "user", turn_id: UUID | None = None) -> DialogTurn:
    return DialogTurn(id=turn_id, thread_id="t", role=role, content=content, seq=seq)


def _entry(
    string: str,
    reason: str = "test_prompt",
    *,
    unit: str = "line",
    sha: str | None = None,
) -> dict[str, object]:
    return {
        "match_kind": "exact",
        "string": string,
        "sha256": sha or sha256_text(string),
        "reason": reason,
        "unit": unit,
        "why_not_pattern": "строка уникальна; шаблон задел бы слова пользователя",
        "source": "tests/unit/test_history_sanitation_policy.py",
        "added": "2026-11-20",
    }


def _registry(*entries: dict[str, object]) -> SanitationRegistry:
    return SanitationRegistry.model_validate({"entries": list(entries)})


def test_service_marker_is_removed_even_with_empty_registry() -> None:
    """Структурный протокол не зависит от реестра: обеднённый реестр его не «пропускает»."""
    decision = HistorySanitationPolicy.decide(
        _turn("<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>", role="assistant"),
        SanitationRegistry(),
    )

    assert decision is not None
    assert decision.reason == "service_marker"
    assert decision.unit == "block"
    assert decision.matched is None


def test_a_multiline_marker_block_runs_till_end_of_turn() -> None:
    """Layout с ``\\n`` — та же единица ``block``: режется вся реплика, а не строка маркера."""
    content = "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>\n<<<UNTRUSTED_HITL_LABEL\nКраткий ответ\n<<<END_UNTRUSTED_HITL_LABEL>>>"

    decision = HistorySanitationPolicy.decide(_turn(content), SanitationRegistry())

    assert decision is not None
    assert (decision.reason, decision.unit, decision.chars) == ("service_marker", "block", len(content))


def test_plain_user_turn_is_kept() -> None:
    assert HistorySanitationPolicy.decide(_turn("позвони Геннадию завтра"), _registry()) is None


def test_substring_of_registry_entry_is_not_removed() -> None:
    """«Геннадий» внутри фразы — это слова пользователя, а не факт-как-реплика."""
    registry = _registry(_entry(_FACT_AS_USER, "fact_as_user"))

    assert HistorySanitationPolicy.decide(_turn("Геннадий"), registry) is None
    assert HistorySanitationPolicy.decide(_turn(f"напиши: {_FACT_AS_USER}"), registry) is None


def test_exact_registry_entry_is_removed_with_reason_and_measured_chars() -> None:
    registry = _registry(_entry(_TEST_PROMPT))

    decision = HistorySanitationPolicy.decide(_turn(_TEST_PROMPT), registry)

    assert decision is not None
    assert decision.reason == "test_prompt"
    assert decision.unit == "line"
    assert decision.matched == _TEST_PROMPT
    assert decision.chars == len(_TEST_PROMPT)


def test_registry_match_is_case_sensitive() -> None:
    """Регистр — часть строки: второго написания в реестре нет, значит его не удаляем."""
    registry = _registry(_entry(_TEST_PROMPT))

    assert HistorySanitationPolicy.decide(_turn(_TEST_PROMPT.lower()), registry) is None


def test_edge_whitespace_breaks_the_match_on_purpose() -> None:
    """Совпадение — байт-в-байт после UTF-8: ``strip`` удалил бы не ту строку.

    «  строка\\n» — другая строка. Если владелец хочет удалить и её, он заводит отдельную
    запись с её хешем; эвристика «похоже» живёт только в ``--report-candidates``.
    """
    registry = _registry(_entry(_TEST_PROMPT))

    assert HistorySanitationPolicy.decide(_turn(_TEST_PROMPT), registry) is not None
    assert HistorySanitationPolicy.decide(_turn(f"  {_TEST_PROMPT}\n"), registry) is None
    assert HistorySanitationPolicy.decide(_turn(f"{_TEST_PROMPT} "), registry) is None


def test_duplicate_registry_entries_are_rejected() -> None:
    with pytest.raises(ValidationError, match="дважды"):
        _registry(_entry(_TEST_PROMPT), _entry(_TEST_PROMPT, "fact_as_user"))


def test_entry_without_why_not_pattern_is_rejected() -> None:
    """Запись без объяснения, почему шаблон не подходит, — эвристика под видом реестра."""
    payload = _entry(_TEST_PROMPT)
    payload.pop("why_not_pattern")
    with pytest.raises(ValidationError):
        _registry(payload)


def test_a_foreign_sha256_is_not_a_config_error_but_a_drift_to_ratify() -> None:
    """Хеш — утверждение о содержимом источника, а не о тексте владельца.

    Модель его не пересчитывает: расхождение — факт о базе (``drift_detected``), который
    обязан увидеть человек. Отвергнуть файл на загрузке значило бы спрятать это расхождение
    за ошибкой конфигурации — и оставить прод непочищенным «по технической причине».
    """
    payload = _entry(_TEST_PROMPT, sha="0" * 64)

    registry = _registry(payload)

    assert registry.entries[0].sha256 == "0" * 64
    assert HistorySanitationPolicy.decide(_turn(_TEST_PROMPT), registry) is not None


def test_registry_cannot_claim_the_block_unit() -> None:
    """``block`` — единица структурного маркера; реестр точных строк её не получает."""
    with pytest.raises(ValidationError, match="block"):
        _registry(_entry(_TEST_PROMPT, unit="block"))


def test_registry_rejects_unknown_reason() -> None:
    with pytest.raises(ValidationError):
        _registry(_entry(_TEST_PROMPT, "looks_like_junk"))


def test_decision_cannot_claim_registry_match_for_structural_marker() -> None:
    with pytest.raises(ValidationError, match="service_marker"):
        SanitationDecision(seq=0, role="user", reason="service_marker", unit="block", matched=_TEST_PROMPT, chars=10)


def test_decision_requires_registry_string_for_registry_reason() -> None:
    with pytest.raises(ValidationError, match="реестр"):
        SanitationDecision(seq=0, role="user", reason="test_prompt", chars=10)


def test_a_marker_decision_must_use_the_block_unit() -> None:
    with pytest.raises(ValidationError, match="block"):
        SanitationDecision(seq=0, role="user", reason="service_marker", unit="line", chars=10)


def test_a_registry_decision_cannot_use_the_block_unit() -> None:
    with pytest.raises(ValidationError, match="block"):
        SanitationDecision(seq=0, role="user", reason="test_prompt", unit="block", matched="x", chars=1)


def _fixture_thread() -> tuple[DialogTurn, ...]:
    """Факт-как-реплика (``line``), фикстура (``pair``), маркер (``block``), живой запрос."""
    rows: tuple[tuple[DialogRole, str], ...] = (
        ("user", "Привет"),
        ("assistant", "Здравствуйте. Чем помочь?"),
        ("user", _FACT_AS_USER),
        ("user", _TEST_PROMPT),
        ("assistant", "Вот разбор рынка."),
        ("assistant", "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>"),
        ("user", "сделай полный разбор файла заявка"),
    )
    return tuple(
        DialogTurn(
            id=UUID(int=index + 1),
            thread_id="t",
            role=role,
            content=content,
            seq=index,
            created_at=datetime(2026, 11, 20, tzinfo=UTC),
        )
        for index, (role, content) in enumerate(rows)
    )


def test_a_fixture_pair_removes_the_question_and_its_answer() -> None:
    """Удалить только вопрос — оставить ответ без вопроса (I5), поэтому пара закрыта."""
    registry = _registry(_entry(_TEST_PROMPT, unit="pair"), _entry(_FACT_AS_USER, "fact_as_user"))

    result = HistorySanitationPolicy.plan_thread(_fixture_thread(), registry)

    assert result.plan is not None
    assert [removal.turn.seq for removal in result.plan.removals] == [2, 3, 4, 5]
    assert [removal.decision.reason for removal in result.plan.removals] == [
        "fact_as_user",
        "test_prompt",
        "test_prompt",
        "service_marker",
    ]
    # Хвост пары ссылается на seq вопроса: по отчёту видно, почему удалён ответ.
    assert [removal.decision.trigger_seq for removal in result.plan.removals] == [None, None, 3, None]
    assert result.blocked == ()


def test_a_line_removal_leaves_the_assistant_answer_alone() -> None:
    """Факт профиля — строка, а не диалоговая пара: ответ ассистента остаётся его ответом."""
    registry = _registry(_entry(_FACT_AS_USER, "fact_as_user", unit="line"))
    turns = (
        _turn(_FACT_AS_USER, seq=0, turn_id=UUID(int=1)),
        _turn("Понял, Gennady.", seq=1, role="assistant", turn_id=UUID(int=2)),
    )

    result = HistorySanitationPolicy.plan_thread(turns, registry)

    assert result.plan is not None
    assert [removal.turn.seq for removal in result.plan.removals] == [0]


def test_an_incomplete_pair_is_reported_and_not_deleted() -> None:
    """Нет следующего ответа — удалять вопрос нельзя, и молчать об этом тоже."""
    registry = _registry(_entry(_TEST_PROMPT, unit="pair"))
    turns = (_turn(_TEST_PROMPT, seq=0, turn_id=UUID(int=1)), _turn("ещё вопрос", seq=1, turn_id=UUID(int=2)))

    result = HistorySanitationPolicy.plan_thread(turns, registry)

    assert result.plan is None
    assert [item.reason for item in result.blocked] == ["pair_without_assistant_reply"]


def test_a_pair_entry_does_not_apply_to_an_assistant_turn() -> None:
    registry = _registry(_entry(_TEST_PROMPT, unit="pair"))
    turns = (
        _turn(_TEST_PROMPT, seq=0, role="assistant", turn_id=UUID(int=1)),
        _turn("ответ", seq=1, role="assistant", turn_id=UUID(int=2)),
    )

    result = HistorySanitationPolicy.plan_thread(turns, registry)

    assert result.plan is None
    assert [item.reason for item in result.blocked] == ["pair_not_a_user_turn"]


def test_a_matched_turn_without_id_is_blocked_not_deleted() -> None:
    result = HistorySanitationPolicy.plan_thread((_turn(_TEST_PROMPT, seq=0),), _registry(_entry(_TEST_PROMPT)))

    assert result.plan is None
    assert [item.reason for item in result.blocked] == ["turn_without_id"]


def test_post_sanitation_detects_an_extra_deletion() -> None:
    """Сверка с ожидаемым набором: лишнее удаление — нарушение, а не «мелкая разница»."""
    before = _fixture_thread()
    registry = _registry(_entry(_TEST_PROMPT, unit="pair"), _entry(_FACT_AS_USER, "fact_as_user"))
    result = HistorySanitationPolicy.plan_thread(before, registry)
    assert result.plan is not None
    removed = frozenset(result.plan.turn_ids())
    # Симулируем лишнее удаление: пропала реплика seq 0, которую план не трогал.
    after = tuple(turn for turn in before if turn.id not in removed and turn.seq != 0)

    violations = verify_post_sanitation(before=before, after=after, removed_ids=removed)

    assert violations
    assert {violation.rule for violation in violations} == {"I5"}


def test_post_sanitation_rejects_a_marker_left_in_the_thread() -> None:
    before = _fixture_thread()
    after = tuple(turn for turn in before if turn.id != UUID(int=1))

    violations = verify_post_sanitation(before=before, after=after, removed_ids=frozenset({UUID(int=1)}))

    assert [(violation.rule, violation.seq) for violation in violations] == [("I4", 5)]


def test_post_sanitation_accepts_the_planned_subset() -> None:
    before = _fixture_thread()
    registry = _registry(_entry(_TEST_PROMPT, unit="pair"), _entry(_FACT_AS_USER, "fact_as_user"))
    result = HistorySanitationPolicy.plan_thread(before, registry)
    assert result.plan is not None
    removed = frozenset(result.plan.turn_ids())
    after = tuple(turn for turn in before if turn.id not in removed)

    assert verify_post_sanitation(before=before, after=after, removed_ids=removed) == ()


def test_shipped_registry_file_is_valid() -> None:
    """Операторский файл — часть контракта: сломанный JSON не должен дожить до выкатки."""
    path = Path(__file__).resolve().parents[2] / "scripts" / "history_sanitation_registry.json"

    registry = SanitationRegistry.model_validate_json(path.read_text(encoding="utf-8"))

    assert registry.version == 2
    assert registry.marker is not None
    assert registry.marker.unit == "block"
    assert set(registry.marker.tokens) == {
        "HITL_CHOICE_RESUME",
        "UNTRUSTED_HITL_LABEL",
        "END_UNTRUSTED_HITL_LABEL",
    }
    assert set(registry.marker.layouts) == {"inline", "newline"}
    for entry in registry.entries:
        assert entry.why_not_pattern.strip()
        assert entry.source.strip()
        # Хеш — заявленный отпечаток источника; его сверяет ратификация, а не модель.
        assert len(entry.sha256) == 64
        assert entry.unit in {"line", "pair"}


def test_an_entry_can_be_built_for_the_owner_text_with_a_claimed_hash() -> None:
    """Запись принимает заявленный хеш: он станет проверяемым при ратификации источника."""
    entry = SanitationEntry.model_validate(_entry("напиши функцию на Python", unit="pair"))

    assert entry.sha256 == sha256_text("напиши функцию на Python")
    assert entry.unit == "pair"
