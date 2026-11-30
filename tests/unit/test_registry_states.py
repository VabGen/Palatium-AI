"""Состояния реестра и предусловия ``--apply`` (SPEC-003 §11 Q1, R1, предусловие окна).

Три гейта, которые держит этот файл:

* ``db_rows=0`` — это ``proposed``, а не ратификация; разные хеши найденных строк —
  ``drift_detected``. Состояние выводится из источника, а не из текста владельца.
* ``--apply`` открывается только ``prod_ratified`` для прод-хранилища и ``fixture_verified``
  для фикстуры; фикстура не может выдать себя за прод.
* санация не удаляет реплику, на которую ссылается ``TurnState``, и не идёт при открытом R1.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

import pytest

from palatium_ai.application.services.history_sanitation import (
    ApplyRefusedError,
    HistorySanitationService,
)
from palatium_ai.domain.memory.ports import ThreadDeletion, ThreadPage
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn
from palatium_ai.domain.policies.history_sanitation import (
    DeletionUnit,
    RegistryEntryVerification,
    RegistryRatification,
    RegistryReason,
    RegistryState,
    SanitationRegistry,
    decide_registry_state,
    observe_registry,
    sanitation_scope_digest,
    sha256_text,
)
from palatium_ai.infrastructure.memory.history_fixture import load_history_fixture

_PROMPT = "Проанализируй рынок электромобилей и сделай вывод по трём сегментам"
_FACT = "User prefers to be addressed as Gennady"
_THREAD = "b6d3498e"
_TURN_ID = UUID("b6d3498e-0001-4000-8000-000000000001")


def _turn(content: str, *, seq: int, turn_id: UUID | None = None, role: DialogRole = "user") -> DialogTurn:
    return DialogTurn(
        id=turn_id or UUID(int=seq + 1),
        thread_id=_THREAD,
        role=role,
        content=content,
        seq=seq,
        created_at=datetime(2026, 11, 18, tzinfo=UTC),
    )


def _entry(string: str, *, unit: str = "line", reason: str = "fact_as_user", sha: str | None = None) -> dict[str, object]:
    return {
        "match_kind": "exact",
        "string": string,
        "sha256": sha or sha256_text(string),
        "reason": reason,
        "unit": unit,
        "why_not_pattern": "строка уникальна целиком; по словам режется живой запрос",
        "source": "owner 2026-11-20",
        "added": "2026-11-20",
    }


def _registry(*entries: dict[str, object]) -> SanitationRegistry:
    return SanitationRegistry.model_validate({"entries": list(entries)})


def test_state_matrix_is_derived_from_the_source() -> None:
    claim = sha256_text(_PROMPT)
    other = sha256_text(f"{_PROMPT}!")

    assert decide_registry_state(claim_sha256=claim, observed_sha256=(), db_rows=0, fixture_rows=0) == "proposed"
    assert decide_registry_state(claim_sha256=claim, observed_sha256=(claim,), db_rows=0, fixture_rows=1) == "fixture_verified"
    assert decide_registry_state(claim_sha256=claim, observed_sha256=(claim,), db_rows=2, fixture_rows=0) == "prod_ratified"
    assert decide_registry_state(claim_sha256=claim, observed_sha256=(other,), db_rows=1, fixture_rows=0) == "drift_detected"
    assert (
        decide_registry_state(claim_sha256=claim, observed_sha256=(claim, other), db_rows=1, fixture_rows=0) == "drift_detected"
    )
    assert decide_registry_state(claim_sha256=claim, observed_sha256=(other,), db_rows=0, fixture_rows=0) == "drift_detected", (
        "строку нашли по сигнатуре, но байты разошлись — это drift, а не отсутствие"
    )
    assert decide_registry_state(claim_sha256=claim, observed_sha256=(other,), db_rows=0, fixture_rows=1) == "drift_detected"


def test_zero_rows_is_not_ratification_even_with_a_matching_claim() -> None:
    registry = _registry(_entry(_PROMPT, unit="pair", reason="test_prompt"))

    (verification,) = observe_registry(registry, (), source="db")

    assert verification.state == "proposed"
    assert verification.db_rows == 0


def test_fixture_rows_never_become_prod_ratified() -> None:
    registry = _registry(_entry(_PROMPT))

    (verification,) = observe_registry(registry, (_turn(_PROMPT, seq=0),), source="fixtures")

    assert verification.state == "fixture_verified"
    assert verification.fixture_rows == 1
    assert verification.db_rows == 0


def test_a_whitespace_twin_is_drift_and_not_a_second_match() -> None:
    """Байт-в-байт: «строка » и «строка» — разные строки, но обнаружение видит обе.

    Именно поэтому состояние — ``drift_detected``: реестр и источник разошлись, и решает
    человек, а не ``strip``.
    """
    registry = _registry(_entry(_PROMPT))
    turns = (_turn(_PROMPT, seq=0), _turn(f"{_PROMPT} ", seq=1))

    (verification,) = observe_registry(registry, turns, source="db")

    assert verification.state == "drift_detected"
    assert len(verification.observed_sha256) == 2
    assert verification.db_rows == 1


def test_scope_digest_is_order_insensitive_and_scope_sensitive() -> None:
    first = _entry(_PROMPT)
    second = _entry(_FACT)
    registry = _registry(first, second)
    a, b = registry.entries

    digest = sanitation_scope_digest(entries=(a, b), thread_ids=("t2", "t1"))
    same = sanitation_scope_digest(entries=(b, a, a), thread_ids=("t1", "t2"))
    other_scope = sanitation_scope_digest(entries=(a, b), thread_ids=("t1",))

    assert digest == same
    assert digest != other_scope


class _Store:
    """Минимальный порт санации с переключателем «прод / фикстура» и контекстом сессии."""

    def __init__(
        self,
        turns: tuple[DialogTurn, ...],
        *,
        production: bool,
        context: dict[str, object] | None = None,
    ) -> None:
        self.is_production = production
        self.turns = turns
        self.deleted: list[tuple[UUID, ...]] = []
        self.context = context

    async def list_thread_ids(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
        return ThreadPage(thread_ids=(_THREAD,), next_cursor=None)

    async def list_turns(self, *, thread_id: str) -> tuple[DialogTurn, ...]:
        return self.turns

    async def delete_turns(self, *, thread_id: str, turn_ids) -> ThreadDeletion:
        doomed = set(turn_ids)
        self.deleted.append(tuple(turn_ids))
        self.turns = tuple(turn for turn in self.turns if turn.id not in doomed)
        return ThreadDeletion(thread_id=thread_id, deleted_count=len(doomed), remaining=self.turns)

    async def insert_turns(self, *, thread_id: str, turns) -> int:
        self.turns = tuple(sorted((*self.turns, *turns), key=lambda item: item.seq))
        return len(turns)

    async def count_exact_content(self, *, content: str) -> int:
        return sum(1 for turn in self.turns if turn.content == content)

    async def read_session_context(self, *, thread_id: str) -> dict[str, object] | None:
        return self.context


def _ratification(state: RegistryState, source: Literal["db", "fixtures"], entry: dict[str, object]) -> RegistryRatification:
    return RegistryRatification(
        source=source,
        entries=(
            RegistryEntryVerification(
                state=state,
                reason=cast("RegistryReason", entry["reason"]),
                unit=cast("DeletionUnit", entry["unit"]),
                claim_sha256=str(entry["sha256"]),
                observed_sha256=(str(entry["sha256"]),),
                db_rows=1 if source == "db" else 0,
                fixture_rows=1 if source == "fixtures" else 0,
                source="owner 2026-11-20",
            ),
        ),
    )


@pytest.mark.asyncio()
async def test_apply_is_refused_when_the_fixture_claims_a_prod_ratification() -> None:
    entry = _entry(_FACT)
    service = HistorySanitationService(store=_Store((_turn(_FACT, seq=0),), production=False), registry=_registry(entry))
    plans = await service.plan(thread_ids=(_THREAD,))

    with pytest.raises(ApplyRefusedError, match="фикстура не доказывает"):
        await service.apply(
            plans,
            ratification=_ratification("prod_ratified", "db", entry),
            expected_registry_sha256=service.scope_digest(plans),
        )


@pytest.mark.asyncio()
async def test_prod_apply_requires_prod_ratified_entries() -> None:
    entry = _entry(_FACT)
    store = _Store((_turn(_FACT, seq=0),), production=True)
    service = HistorySanitationService(store=store, registry=_registry(entry))
    plans = await service.plan(thread_ids=(_THREAD,))

    with pytest.raises(ApplyRefusedError, match="prod_ratified"):
        await service.apply(
            plans,
            ratification=_ratification("fixture_verified", "fixtures", entry),
            expected_registry_sha256=service.scope_digest(plans),
        )
    assert store.deleted == []


@pytest.mark.asyncio()
async def test_apply_is_refused_without_the_dry_run_digest() -> None:
    entry = _entry(_FACT)
    store = _Store((_turn(_FACT, seq=0),), production=False)
    service = HistorySanitationService(store=store, registry=_registry(entry))
    plans = await service.plan(thread_ids=(_THREAD,))

    with pytest.raises(ApplyRefusedError, match="отпечаток dry-run"):
        await service.apply(
            plans,
            ratification=_ratification("fixture_verified", "fixtures", entry),
            expected_registry_sha256="",
        )
    with pytest.raises(ApplyRefusedError, match="не совпал"):
        await service.apply(
            plans,
            ratification=_ratification("fixture_verified", "fixtures", entry),
            expected_registry_sha256="0" * 64,
        )
    assert store.deleted == []


@pytest.mark.asyncio()
async def test_apply_is_refused_while_r1_is_open() -> None:
    entry = _entry(_FACT)
    store = _Store((_turn(_FACT, seq=0),), production=False)
    service = HistorySanitationService(store=store, registry=_registry(entry))
    plans = await service.plan(thread_ids=(_THREAD,))

    with pytest.raises(ApplyRefusedError, match="R1"):
        await service.apply(
            plans,
            ratification=_ratification("fixture_verified", "fixtures", entry),
            expected_registry_sha256=service.scope_digest(plans),
            r1_closed=False,
        )
    assert store.deleted == []


@pytest.mark.asyncio()
async def test_apply_is_refused_when_turn_state_anchors_a_removed_turn() -> None:
    """``TurnState.requirements[].source_turn_id`` — опора состояния; её нельзя вырезать молча."""
    entry = _entry(_PROMPT, unit="pair", reason="test_prompt")
    turns = (
        _turn(_PROMPT, seq=0, turn_id=_TURN_ID),
        _turn("ответ", seq=1, role="assistant"),
    )
    context = {
        "turn_state": {
            "requirements": [{"id": "req-1", "text": "тезисы", "source_turn_id": str(_TURN_ID)}],
        },
    }
    store = _Store(turns, production=False, context=context)
    service = HistorySanitationService(store=store, registry=_registry(entry))
    plans = await service.plan(thread_ids=(_THREAD,))

    with pytest.raises(ApplyRefusedError, match="TurnState"):
        await service.apply(
            plans,
            ratification=_ratification("fixture_verified", "fixtures", entry),
            expected_registry_sha256=service.scope_digest(plans),
        )
    assert store.deleted == []


def test_shipped_registry_and_fixture_are_both_loadable() -> None:
    """Операторские файлы — часть контракта: сломанный JSON не должен дожить до выкатки."""
    by_path = Path(__file__).resolve().parents[2]
    registry = SanitationRegistry.model_validate_json(
        (by_path / "scripts" / "history_sanitation_registry.json").read_text(encoding="utf-8"),
    )
    fixture = load_history_fixture(by_path / "tests" / "golden" / "fixtures" / "history_thread_b6d3498e.json")

    verifications = observe_registry(registry, fixture.to_turns(), source="fixtures")

    assert registry.marker is not None
    assert [item.state for item in verifications] == ["fixture_verified"] * len(registry.entries)
