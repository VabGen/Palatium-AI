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
import type { PluginCardPayload, PluginCredentialPayload } from '../api/client';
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
  action: PluginAction;
  adminConfigured: boolean | null;
  connection: PluginCardPayload['connection'];
  accent: string;
  kind: PluginCardPayload['kind'];
  missingCredentials: readonly PluginCredentialPayload[];
  /** Права, которые коннектор попросит у провайдера (показываются до «входа»). */
  scopes: readonly string[];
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
  return {
    id: card.id,
    name: card.name,
    description: card.description,
    category: pluginCategoryOf(card),
    action: card.action,
    adminConfigured: card.admin_configured ?? null,
    connection: card.connection ?? null,
    accent: pluginAccent(card.id),
    kind: card.kind,
    missingCredentials: card.missing_credentials ?? [],
    scopes: card.scopes ?? [],
  };
}

export function toPluginItems(cards: readonly PluginCardPayload[]): PluginItem[] {
  return cards.map(toPluginItem);
}

/**
 * Names of what the deployment st