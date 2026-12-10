/**
 * Plugin catalog mapping (ADR-0043 S3/S4.0/S4.1).
 *
 * The server decides what exists, what the deployment configured, what the caller allowed
 * and therefore what the button does; the browser only adds brand accents and label keys.
 * These tests pin that split — the action is never re-derived in the browser, an unknown
 * area must not make a card disappear, and an unknown brand falls back to the neutral
 * accent instead of borrowing another's.
 */
import { describe, expect, it } from 'vitest';

import type {
  BuiltinPluginCardPayload,
  ConnectorPluginCardPayload,
  PluginCardPayload,
} from '../../src/api/client';
import {
  canDisconnect,
  isActionDisabled,
  isUsable,
  missingCredentialKeys,
  pluginAccent,
  pluginActionLabelKey,
  pluginCategoryOf,
  pluginStateBadgeKey,
  toPluginItem,
  toPluginItems,
} from '../../src/lib/pluginCatalog';

const connector = (
  overrides: Partial<ConnectorPluginCardPayload> = {}
): ConnectorPluginCardPayload => ({
  id: 'gmail',
  name: 'Gmail',
  description: 'Gmail management tool',
  kind: 'connector',
  area: 'productivity',
  admin_configured: false,
  tools_ready: false,
  provider: 'google',
  connection: 'not_connected',
  account_label: null,
  connected_at: null,
  expires_at: null,
  action: 'unavailable',
  missing_credentials: [
    { key: 'GOOGLE_OAUTH_CLIENT_ID', purpose: 'OAuth client', kind: 'deployment', secret: true },
  ],
  scopes: ['https://www.googleapis.com/auth/gmail.readonly'],
  reason: 'not_configured',
  ...overrides,
});

const builtin = (overrides: Partial<BuiltinPluginCardPayload> = {}): BuiltinPluginCardPayload => ({
  id: 'pdf',
  name: 'PDF',
  description: 'PDF document tool',
  kind: 'document_tool',
  area: 'productivity',
  status: 'installed',
  action: 'use',
  missing_credentials: [],
  ...overrides,
});

describe('toPluginItem', () => {
  it('keeps the server action instead of re-deriving it', () => {
    const item = toPluginItem(
      connector({
        admin_configured: true,
        action: 'sign_in',
        missing_credentials: [],
        reason: 'account_not_connected',
      })
    );
    expect(item.action).toBe('sign_in');
    expect(item.adminConfigured).toBe(true);
    expect(item.connection).toBe('not_connected');
    expect(isUsable(item)).toBe(false);
    expect(isActionDisabled(item)).toBe(false);
  });

  it('marks a connected connector usable and shows its account', () => {
    const item = toPluginItem(
      connector({
        admin_configured: true,
        tools_ready: true,
        connection: 'connected',
        account_label: 'user@gmail.com',
        action: 'use',
        missing_credentials: [],
        reason: null,
      })
    );
    expect(isUsable(item)).toBe(true);
    expect(isActionDisabled(item)).toBe(false);
    expect(item.accountLabel).toBe('user@gmail.com');
    expect(pluginStateBadgeKey(item)).toBe('plugins.state.connected');
    expect(canDisconnect(item)).toBe(true);
  });

  it('does not call a connected account usable while the tool is unpublished', () => {
    /* Клиент настроен и вход прошёл, но сервера ещё нет: «Использовать» было бы ложью. */
    const item = toPluginItem(
      connector({
        admin_configured: true,
        tools_ready: false,
        connection: 'connected',
        action: 'unavailable',
        reason: 'tool_not_published',
      })
    );
    expect(item.toolsReady).toBe(false);
    expect(item.connection).toBe('connected');
    expect(isUsable(item)).toBe(false);
    expect(isActionDisabled(item)).toBe(true);
    /* «Скоро» — честная заглушка вместо «Недоступно» и вместо ложного «Использовать». */
    expect(pluginActionLabelKey(item)).toBe('plugins.soon');
    expect(canDisconnect(item)).toBe(true);
  });

  it('disables only the unavailable state', () => {
    const item = toPluginItem(connector({ action: 'unavailable' }));
    expect(isUsable(item)).toBe(false);
    expect(isActionDisabled(item)).toBe(true);
    expect(missingCredentialKeys(item)).toEqual(['GOOGLE_OAUTH_CLIENT_ID']);
    expect(pluginActionLabelKey(item)).toBe('plugins.unavailable');
    expect(pluginStateBadgeKey(item)).toBeNull();
    expect(canDisconnect(item)).toBe(false);
  });

  it('keeps `null` admin_configured distinct from `false`', () => {
    /* `null` — ящик настраивает пользователь; `false` — не настроен администратор. */
    const mailbox = toPluginItem(
      connector({
        id: 'email',
        provider: '',
        admin_configured: null,
        action: 'connect_account',
        reason: 'account_not_connected',
      })
    );
    expect(mailbox.adminConfigured).toBeNull();
    expect(mailbox.provider).toBeNull();
    expect(mailbox.action).toBe('connect_account');
    expect(pluginActionLabelKey(mailbox)).toBe('plugins.connectAccount');
  });

  it('keeps an expired link distinct from a missing one', () => {
    const item = toPluginItem(
      connector({
        admin_configured: true,
        connection: 'expired',
        action: 'reconnect',
        missing_credentials: [],
        reason: 'session_expired',
      })
    );
    expect(item.connection).toBe('expired');
    expect(item.action).toBe('reconnect');
    expect(pluginStateBadgeKey(item)).toBe('plugins.state.expired');
    expect(canDisconnect(item)).toBe(false);
  });

  it('does not invent a connection for a built-in tool', () => {
    const item = toPluginItem(builtin());
    expect(item.kind).toBe('document_tool');
    expect(item.status).toBe('installed');
    expect(item.connection).toBeNull();
    expect(item.adminConfigured).toBeNull();
    expect(item.accountLabel).toBeNull();
    expect(pluginStateBadgeKey(item)).toBeNull();
    expect(isUsable(item)).toBe(true);
  });
});

describe('pluginActionLabelKey', () => {
  it('asks to connect an account, not to sign in to Palatium', () => {
    const item = toPluginItem(
      connector({ admin_configured: true, action: 'sign_in', missing_credentials: [] })
    );
    expect(pluginActionLabelKey(item)).toBe('plugins.connect');
  });

  it('gives every action its own label, including reconnect', () => {
    expect(pluginActionLabelKey(toPluginItem(builtin()))).toBe('plugins.use');
    expect(
      pluginActionLabelKey(
        toPluginItem(connector({ admin_configured: null, action: 'connect_account' }))
      )
    ).toBe('plugins.connectAccount');
    expect(
      pluginActionLabelKey(
        toPluginItem(connector({ admin_configured: true, connection: 'expired', action: 'reconnect' }))
      )
    ).toBe('plugins.reconnect');
    expect(pluginActionLabelKey(toPluginItem(connector({ action: 'unavailable' })))).toBe(
      'plugins.unavailable'
    );
  });
});

describe('pluginCategoryOf', () => {
  it('maps a known area as-is', () => {
    expect(pluginCategoryOf(connector({ area: 'research' }))).toBe('research');
  });

  it('sends an unknown area to productivity instead of hiding the card', () => {
    expect(pluginCategoryOf(connector({ area: 'something-new' }))).toBe('productivity');
  });
});

describe('pluginAccent', () => {
  it('uses the brand colour for a known plugin', () => {
    expect(pluginAccent('gmail')).toBe('#ea4335');
  });

  it('falls back to neutral for an unknown id', () => {
    expect(pluginAccent('unknown-plugin')).toBe('#6b7280');
  });
});

describe('toPluginItems', () => {
  it('preserves order and count', () => {
    const items = toPluginItems([connector(), builtin()]);
    expect(items.map(item => item.id)).toEqual(['gmail', 'pdf']);
    expect(items[1]!.category).toBe('productivity');
  });

  it('tolerates a server that omits the credential list', () => {
    const payload = { ...connector(), missing_credentials: undefined } as unknown as PluginCardPayload;
    expect(toPluginItem(payload).missingCredentials).toEqual([]);
  });
});
