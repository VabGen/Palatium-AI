# src/palatium_ai/domain/integrations/__init__.py

"""Внешние интеграции и каталог плагинов (ADR-0043, трек B)."""

from __future__ import annotations

from palatium_ai.domain.integrations.catalog import (
    PLUGIN_AREAS,
    PluginAction,
    PluginArea,
    PluginCredential,
    PluginCredentialMode,
    PluginEntry,
    PluginKind,
    PluginProvider,
    PluginSpec,
    plugin_action,
    plugin_catalog,
    plugin_spec,
)
from palatium_ai.domain.integrations.connection import (
    PLUGIN_CONNECTION_STATES,
    ConnectorSecretStorePort,
    PluginConnection,
    PluginConnectionState,
    PluginConnectionStorePort,
    effective_states,
    secret_ref_for,
)
from palatium_ai.domain.integrations.oauth import (
    OAuthClientSpec,
    OAuthError,
    OAuthProvider,
    OAuthTokenResponseError,
    OAuthTokens,
    authorize_url,
    code_challenge_s256,
    connection_expires_at,
    parse_token_response,
    token_request_form,
)

__all__ = [
    "PLUGIN_AREAS",
    "PLUGIN_CONNECTION_STATES",
    "ConnectorSecretStorePort",
    "OAuthClientSpec",
    "OAuthError",
    "OAuthProvider",
    "OAuthTokenResponseError",
    "OAuthTokens",
    "PluginAction",
    "PluginArea",
    "PluginConnection",
    "PluginConnectionState",
    "PluginConnectionStorePort",
    "PluginCredential",
    "PluginCredentialMode",
    "PluginEntry",
    "PluginKind",
    "PluginProvider",
    "PluginSpec",
    "authorize_url",
    "code_challenge_s256",
    "connection_expires_at",
    "effective_states",
    "parse_token_response",
    "plugin_action",
    "plugin_catalog",
    "plugin_spec",
    "secret_ref_for",
    "token_request_form",
]
