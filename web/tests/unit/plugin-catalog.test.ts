/**
 * Plugin catalog mapping (ADR-0043 S3).
 *
 * The server decides what exists and whether it runs; the browser only adds brand accents
 * and the wording of the "needs keys" hint. These tests pin that split: an unknown area
 * must not make a card disappear, an unavailable connector must keep its key list, and an
 * unknown brand must fall back to the neutral accent instead of borrowing another's.
 */
import { describe, expect, it } from 'vitest';

import type { PluginCardPayload } from '../../src/api/client';
import {
  isUsable,
  missingCredentialKeys,
  pluginAccent,
  pluginCategoryOf,
  toPluginItem,
  toPluginItems,
} from '../../src/lib/pluginCatalog';

const card = (overrides: Partial<PluginCardPayload> = {}): PluginCardPayload => ({
  id: 'gmail',
  name: 'Gmail',
  description: 'Gmail management tool',
  kind: 'connector',
  area: 'productivity',
  status: 'unavailable',
  missing_credentials: [
    { key: 'GOOGLE_OAUTH_CLIENT_ID', purpose: 'OAuth client', kind: 'deployment', secret: true },
  ],
  scopes: ['https://www.googleapis.com/auth/gmail.modify'],
  reason: 'not_configured',
  ...overrides,
});

describe('toPluginItem', () => {
  it('keeps the server status and derives `installed` from it', () => {
    const item = toPluginItem(card({ status: 'installed', missing_credentials: [] }));
    expect(item.status).toBe('installed');
    expect(item.installed).toBe(true);
    expect(isUsable(item)).toBe(true);
  });

  it('keeps the missing keys of an unavailable connector', () => {
    const item = toPluginItem(card());
    expect(item.installed).toBe(false);
    expect(isUsable(item)).toBe(false);
    expect(missingCredentialKeys(item)).toEqual(['GOOGLE_OAUTH_CLIENT_ID']);
  });

  it('never marks an available-but-not-installed plugin usable', () => {
    const item = toPluginItem(card({ status: 'available', missing_credentials: [] }));
    expect(item.installed).toBe(false);
    expect(isUsable(item)).toBe(false);
  });
});

describe('pluginCategoryOf', () => {
  it('maps a known area as-is', () => {
    expect(pluginCategoryOf(card({ area: 'research' }))).toBe('research');
  });

  it('sends an unknown area to productivity instead of hiding the card', () => {
    expect(pluginCategoryOf(card({ area: 'something-new' }))).toBe('productivity');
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
    const items = toPluginItems([
      card(),
      card({ id: 'pdf', kind: 'document_tool', status: 'installed' }),
    ]);
    expect(items.map(item => item.id)).toEqual(['gmail', 'pdf']);
    expect(items[1]!.category).toBe('productivity');
  });

  it('tolerates a server that omits the credential list', () => {
    const payload = { ...card(), missing_credentials: undefined } as unknown as PluginCardPayload;
    expect(toPluginItem(payload).missingCredentials).toEqual([]);
  });
});
