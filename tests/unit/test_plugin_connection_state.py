# tests/unit/test_plugin_connection_state.py

"""Таблица состояний кнопки и срок жизни связи (ADR-0043 S4.0).

Четыре строки ТЗ — ``admin_configured=false`` → «Недоступно», ``not_connected`` →
«Войти», ``connected`` → «Использовать», ``expired`` → «Переподключить» — проверяются
по одной на тест, плюс пятая для ящика IMAP, где администратора нет вовсе.

``expired`` — не украшение: он появляется сам, как только истекает refresh token (в
режиме Google Testing это 7 дней), и без него карточка предлагала бы «Использовать»
мёртвый доступ.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from palatium_ai.domain.integrations import (
    PluginAction,
    PluginConnection,
    PluginConnectionState,
    PluginCredentialMode,
    PluginKind,
    plugin_action,
)
from palatium_ai.domain.integrations.connection import effective_states

_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _action(
    *,
    kind: PluginKind = "connector",
    credential_mode: PluginCredentialMode = "oauth",
    admin_configured: bool | None = True,
    connection: PluginConnectionState | None = None,
) -> PluginAction:
    return plugin_action(
        kind=kind,
        credential_mode=credential_mode,
        admin_configured=admin_configured,
        connection=connection,
    )


def test_admin_not_configured_shows_unavailable() -> None:
    """Админ не задал клиент — «Войти» было бы ложью: вход физически не с чем делать."""
    assert _action(admin_configured=False, connection=None) == "unavailable"


def test_admin_not_configured_wins_over_a_stale_connection() -> None:
    """Клиент убрали, связь в базе осталась: «Использовать» соврал бы про вызов."""
    assert _action(admin_configured=False, connection="connected") == "unavailable"
    assert _action(admin_configured=False, connection="expired") == "unavailable"


def test_not_connected_shows_sign_in() -> None:
    assert _action(admin_configured=True, connection=None) == "sign_in"
    assert _action(admin_configured=True, connection="not_connected") == "sign_in"


def test_connected_shows_use() -> None:
    assert _action(admin_configured=True, connection="connected") == "use"


def test_expired_shows_reconnect() -> None:
    assert _action(admin_configured=True, connection="expired") == "reconnect"


def test_account_form_connector_offers_the_form_not_the_admin() -> None:
    """Ящик IMAP: ``admin_configured=None`` — администратор не при чём, нужна форма."""
    assert _action(credential_mode="account_form", admin_configured=None, connection=None) == "connect_account"


def test_account_form_connector_can_still_be_used_and_reconnected() -> None:
    assert _action(credential_mode="account_form", admin_configured=None, connection="connected") == "use"
    assert _action(credential_mode="account_form", admin_configured=None, connection="expired") == "reconnect"


def test_document_tool_is_always_usable() -> None:
    assert _action(kind="document_tool", credential_mode="none", admin_configured=True) == "use"


def test_a_connection_past_its_expiry_is_expired() -> None:
    """Срок жизни связи истёк — карточка обязана просить переподключение."""
    connection = PluginConnection(
        plugin_id="gmail",
        status="connected",
        expires_at=_NOW - timedelta(seconds=1),
    )
    assert connection.effective_state(now=_NOW) == "expired"


def test_an_expiry_at_this_instant_is_already_expired() -> None:
    """Граница включительно: «истекает сейчас» — уже не доступ."""
    connection = PluginConnection(plugin_id="gmail", status="connected", expires_at=_NOW)
    assert connection.effective_state(now=_NOW) == "expired"


def test_a_live_connection_stays_connected() -> None:
    connection = PluginConnection(
        plugin_id="gmail",
        status="connected",
        expires_at=_NOW + timedelta(days=7),
    )
    assert connection.effective_state(now=_NOW) == "connected"


def test_a_connection_without_expiry_stays_connected() -> None:
    """Пустой ``expires_at`` = бессрочный доступ (например, сервисный аккаунт)."""
    assert PluginConnection(plugin_id="gmail", status="connected").effective_state(now=_NOW) == "connected"


def test_not_connected_is_never_promoted_by_the_clock() -> None:
    connection = PluginConnection(plugin_id="gmail", status="not_connected", expires_at=_NOW + timedelta(days=1))
    assert connection.effective_state(now=_NOW) == "not_connected"


def test_expired_stays_expired_even_without_a_date() -> None:
    """``expired`` из БД — уже решение провайдера; часы его не отменяют."""
    assert PluginConnection(plugin_id="gmail", status="expired").effective_state(now=_NOW) == "expired"


def test_effective_states_keys_by_plugin_id() -> None:
    states = effective_states(
        (
            PluginConnection(plugin_id="gmail", status="connected"),
            PluginConnection(plugin_id="drive", status="connected", expires_at=_NOW - timedelta(hours=1)),
        ),
        now=_NOW,
    )
    assert dict(states) == {"gmail": "connected", "drive": "expired"}


@pytest.mark.parametrize("status", ("not_connected", "connected", "expired"))
def test_every_state_maps_to_an_action(status: PluginConnectionState) -> None:
    """Ни одно состояние словаря не проваливается в «нет действия»."""
    action = _action(admin_configured=True, connection=status)
    assert action in {"use", "sign_in", "reconnect"}
