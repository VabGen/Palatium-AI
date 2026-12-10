/**
 * Plugin catalog → shelf cards (ADR-0043 S3/S4.0).
 *
 * The server owns the catalog: which plugins exist, what the deployment configured, what
 * the caller allowed, and therefore what the button does. The browser owns only the looks
 * — brand accents and the wording of the blockers — so this module is a pure mapping and
 * is tested without React.
 *
 * Why the split matters: the mock catalog this replaces marked Gmail installed while no
 * OAuth client existed, so a card promised a send that could only fail. Now the action is
 * derived once, on the server, from `admin_configured` and the caller's `connection`.
 */
import type { ConnectorConnectionState, PluginCardPayload, PluginCredentialPayload } from '../api/client';
import type { MessageKey } from '../i18n/messages';
import type { PluginSectionId } from './pluginLayout';

export type { PluginCardPayload, PluginCredentialPayload };

/** The five button states — the server's closed vocabulary, mirrored for exhaustiveness. */
export type PluginAction = PluginCardPayload['action'];

/** UI card: the API card plus the brand accent and a section the rail can scroll to. */
export type PluginItem = {
  id: string;
  name: string;
  description: string;
  category: PluginSectionId;
  kind: PluginCardPayload['kind'];
  action: PluginAction;
  /** `installed` только у встроенного инструмента; у коннектора — `null`. */
  status: 'installed' | null;
  adminConfigured: boolean | null;
  /** Опубликован ли сервер инструмента (см. `admin_configured` в payload). */
  toolsReady: boolean;
  /** Провайдер OAuth: нужен для честного «вы перейдёте к Google». */
  provider: 'google' | 'microsoft' | null;
  /** У коннектора всегда одно из трёх; у документного инструмента — `null`. */
  connection: ConnectorConnectionState | null;
  /** «Аккаунт: user@gmail.com» — подпись из userinfo, показывается без диалога. */
  accountLabel: string | null;
  accent: string;
  missingCredentials: readonly PluginCredentialPayload[];
  /** Права, которые коннектор попросит у провайдера (показываются до «входа»). */
  scopes: readonly string[];
  reason: string | null;
};

/**
 * Brand colours, keyed by plugin id. Design data, not capability: an unknown id gets the
 * neutral accent instead of borrowing someone else's brand.
 */
const ACCENTS: Record<string, string> = {
  pdf: '#e53935',
  excel: '#43a047',
  word: '#1e88e5',
  gmail: '#ea4335',
  email: '#5f6368',
  calendar: '#4285f4',
  drive: '#34a853',
  outlook: '#0f6cbd',
  teams: '#6264a7',
  notion: '#111111',
  slack: '#611f69',
  figma: '#a259ff',
  tripo: '#fb8c00',
  'image-gen': '#8e24aa',
  academic: '#5e35b1',
  'global-finance': '#00897b',
  'world-bank': '#039be5',
  imf: '#3949ab',
  'intl-orgs': '#546e7a',
  sec: '#1a3c6e',
};

const NEUTRAL_ACCENT = '#6b7280';

/** Areas the rail knows; anything else lands in Productivity rather than disappearing. */
const KNOWN_AREAS = new Set<PluginSectionId>([
  'finance',
  'productivity',
  'creative',
  'threeD',
  'developer',
  'research',
  'legal',
]);

export function pluginAccent(id: string): string {
  return ACCENTS[id] ?? NEUTRAL_ACCENT;
}

export function pluginCategoryOf(card: PluginCardPayload): PluginSectionId {
  const area = card.area as PluginSectionId;
  return KNOWN_AREAS.has(area) ? area : 'productivity';
}

/** One API card → one shelf card. The action stays the server's; nothing is re-derived. */
export function toPluginItem(card: PluginCardPayload): PluginItem {
  /* Built-in tools carry no `connection`/`admin_configured` at all: reading them as
     `null` here would push the "connected?" question onto the UI. */
  const connector = card.kind === 'connector' ? card : null;
  return {
    id: card.id,
    name: card.name,
    description: card.description,
    category: pluginCategoryOf(card),
    kind: card.kind,
    action: card.action,
    status: card.kind === 'document_tool' ? card.status : null,
    adminConfigured: connector ? connector.admin_configured : null,
    toolsReady: connector ? connector.tools_ready : true,
    provider: connector && connector.provider ? connector.provider : null,
    connection: connector ? connector.connection : null,
    accountLabel: connector?.account_label ?? null,
    accent: pluginAccent(card.id),
    missingCredentials: card.missing_credentials ?? [],
    scopes: connector?.scopes ?? [],
    reason: connector?.reason ?? null,
  };
}

export function toPluginItems(cards: readonly PluginCardPayload[]): PluginItem[] {
  return cards.map(toPluginItem);
}

/**
 * Names of what the deployment still needs, for the "needs keys" hint.
 *
 * Only keys, never values: the card explains the blocker, it does not leak a secret.
 * The server already withholds these from non-admins, so an empty list is meaningful.
 */
export function missingCredentialKeys(item: PluginItem): string[] {
  return item.missingCredentials.map(credential => credential.key);
}

/** A card can be acted on only when the tool really runs (`use`). */
export function isUsable(item: PluginItem): boolean {
  return item.action === 'use';
}

/**
 * Badge shown on the card itself, without opening a dialog (product rule: the state is
 * visible at a glance). `null` — nothing to state beyond the button.
 */
export function pluginStateBadgeKey(item: PluginItem): MessageKey | null {
  if (item.kind !== 'connector') return null;
  if (item.connection === 'connected') return 'plugins.state.connected';
  if (item.connection === 'expired') return 'plugins.state.expired';
  return null;
}

/** «Отключить» exists only where there is something to revoke. */
export function canDisconnect(item: PluginItem): boolean {
  return item.kind === 'connector' && item.connection === 'connected';
}

/**
 * Button label per state — one row of the table, no guessing in the component.
 *
 * `unavailable` splits in two: a missing admin client is a blocker («Недоступно»), while a
 * connected account whose server is not published is «Скоро» — the consent is kept, only
 * the call is not there yet. Both stay disabled.
 */
export function pluginActionLabelKey(item: PluginItem): MessageKey {
  if (item.action === 'unavailable') {
    return item.connection === 'connected' ? 'plugins.soon' : 'plugins.unavailable';
  }
  switch (item.action) {
    case 'use':
      return 'plugins.use';
    case 'sign_in':
      /* «Подключить», а не «Войти»: пользователь подключает аккаунт, а не входит в Palatium. */
      return 'plugins.connect';
    case 'connect_account':
      return 'plugins.connectAccount';
    case 'reconnect':
      return 'plugins.reconnect';
  }
}

/** Only `unavailable` takes the button out of play; the other four open something. */
export function isActionDisabled(item: PluginItem): boolean {
  return item.action === 'unavailable';
}
