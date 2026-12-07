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
    plugin_action,
    plugin_catalog,
)
from palatium_ai.domain.integrations.connection import (
    PLUGIN_CONNECTION_STATES,
    PluginConnection,
    PluginConnectionState,
    PluginConnectionStorePort,
    effective_states,
)

__all__ = [
    "PLUGIN_AREAS",
    "PLUGIN_CONNECTION_STATES",
    "PluginAction",
    "PluginArea",
    "PluginConnection",
    "PluginConnectionState",
    "PluginConnectionStorePort",
    "PluginCredential",
    "PluginCredentialMode",
    "PluginEntry",