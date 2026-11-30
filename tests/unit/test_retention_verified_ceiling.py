# tests/unit/test_retention_verified_ceiling.py

"""The absolute ceiling on one verification period (ADR 0008 / I22).

``GREATEST(old, new)`` lets activity extend a verified row, and ``put`` recomputes the
incoming deadline from ``now`` — so a fact that is re-saved often lives forever. The
ceiling is a bound on *automatic* extension: an explicit human confirmation starts a new
period, a plain re-save does not. These tests pin the policy's arithmetic and anchor
precedence; the adapter's SQL half lives in
``tests/integration/test_memory_postgres_verified_ceiling.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from palatium_ai.application.services.retention.windows import retention_windows_from_settings
from palatium_ai.core.config.retention import RetentionConfig
from palatium_ai.core.config.settings import Settings
from palatium_ai.domain.memory.types import MEMORY_EXPLICIT_WRITE_KEY, MEMORY_VERIFIED_ANCHOR_KEY
from palatium_ai.domain.policies.retention import DEFAULT_RETENTION_WINDOWS, RetentionPolicy, RetentionWindows

_NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
_CREATED = _NOW - timedelta(days=400)


def test_the_default_ceiling_is_one_year() -> None:
    assert RetentionWindows().memory_verified_max_days == 365
    assert DEFAULT_RETENTION_WINDOWS.memory_verified_max_days == 365
    assert RetentionConfig().memory_verified_max_days == 365


def test_the_ceiling_is_a_wiring_default_not_a_magic_number() -> None:
    windows = retention_windows_from_settings(
        Settings(retention=RetentionConfig.model_validate({})),
    )

    assert windows.memory_verified_max_days == 365


def test_the_ceiling_is_anchor_plus_window() -> None:
    windows = RetentionWindows(memory_verified_max_days=30)

    assert RetentionPolicy.verified_ceiling(anchor=_NOW, windows=windows) == _NOW + timedelta(days=30)


def test_a_naive_anchor_is_refused() -> None:
    """Same contract as every other retention helper: clocks are injected, UTC or raise."""
    with pytest.raises(ValueError, match="timezone-aware"):
        RetentionPolicy.verified_ceiling(anchor=datetime(2026, 11, 26, 12, 0))


def test_an_explicit_confirmation_starts_a_new_period() -> None:
    """«запомни …» / HITL «подтвердить» is the only event that buys another year."""
    stored = {MEMORY_VERIFIED_ANCHOR_KEY: _CREATED.isoformat()}
    incoming = {MEMORY_EXPLICIT_WRITE_KEY: True}

    anchor = RetentionPolicy.verified_anchor(created_at=_CREATED, stored=stored, incoming=incoming, now=_NOW)

    assert anchor == _NOW


@pytest.mark.parametrize("incoming", ({}, {"text": "restated"}, {MEMORY_EXPLICIT_WRITE_KEY: False}))
def test_a_plain_resave_keeps_the_stored_anchor(incoming: dict[str, object]) -> None:
    """Otherwise every extract retry would silently grant a fresh year."""
    stored = {MEMORY_VERIFIED_ANCHOR_KEY: _CREATED.isoformat()}

    anchor = RetentionPolicy.verified_anchor(created_at=_CREATED, stored=stored, incoming=incoming, now=_NOW)

    assert anchor == _CREATED


def test_an_anchor_carried_in_the_incoming_value_wins_over_the_stored_one() -> None:
    """Backfills and migrations may move the period forward without faking a human confirm."""
    moved = _NOW - timedelta(days=10)
    stored = {MEMORY_VERIFIED_ANCHOR_KEY: _CREATED.isoformat()}
    incoming = {MEMORY_VERIFIED_ANCHOR_KEY: moved.isoformat()}

    anchor = RetentionPolicy.verified_anchor(created_at=_CREATED, stored=stored, incoming=incoming, now=_NOW)

    assert anchor == moved


@pytest.mark.parametrize("stored", (None, {}, {MEMORY_VERIFIED_ANCHOR_KEY: "not-a-date"}, {MEMORY_VERIFIED_ANCHOR_KEY: 42}))
def test_a_legacy_or_unreadable_row_falls_back_to_created_at(stored: dict[str, object] | None) -> None:
    """Fail-closed: an unreadable anchor can only make the ceiling earlier, never later."""
    anchor = RetentionPolicy.verified_anchor(created_at=_CREATED, stored=stored, incoming={}, now=_NOW)

    assert anchor == _CREATED


def test_a_naive_stored_anchor_is_read_as_utc() -> None:
    stored = {MEMORY_VERIFIED_ANCHOR_KEY: "2026-01-01T00:00:00"}

    anchor = RetentionPolicy.verified_anchor(created_at=_CREATED, stored=stored, incoming={}, now=_NOW)

    assert anchor == datetime(2026, 1, 1, tzinfo=UTC)


def test_the_boundary_itself_is_past_the_ceiling() -> None:
    """«Достигнут потолок» is inclusive: at exactly 365 days the fact needs re-confirmation."""
    windows = RetentionWindows(memory_verified_max_days=365)
    boundary = RetentionPolicy.verified_ceiling(anchor=_NOW, windows=windows)

    assert RetentionPolicy.past_verified_ceiling(anchor=_NOW, now=boundary, windows=windows) is True
    assert RetentionPolicy.past_verified_ceiling(anchor=_NOW, now=boundary - timedelta(seconds=1), windows=windows) is False
