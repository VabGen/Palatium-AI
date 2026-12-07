/**
 * Plugin shelf layout — where a card sits, not whether it works.
 *
 * The catalog itself comes from `GET /api/plugins` (ADR-0043 S3): statuses and names are
 * the server's, because only it knows which connector is configured. What stays in the
 * browser is presentation — section ids and the curated row order Kimi uses — so this
 * module holds no plugin data beyond ids the server is expected to return.
 */

export type PluginSectionId =
  | 'installed'
  | 'featured'
  | 'finance'
  | 'productivity'
  | 'creative'
  | 'threeD'
  | 'developer'
  | 'research'
  | 'legal';

/**
 * Composer tray stack (overlapping logos next to «Плагины») — kimi.ai shows
 * Gmail / Drive / Calendar here, independent of the Recommended rows.
 */
export const TRAY_PLUGIN_IDS = ['gmail', 'drive', 'calendar'] as const;

/**
 * Composer popover «Рекомендации» rows (kimi.ai: Calendar, Slack, Figma).
 * Tray logos are not repeated here.
 */
export const RECOMMENDED_PLUGIN_IDS = ['calendar', 'slack', 'figma'] as const;

/**
 * Composer popover «Установленные» — first toolkit tools only; the full
 * installed set lives on `/plugins` behind «Управление плагинами».
 */
export const POPOVER_INSTALLED_PLUGIN_IDS = ['pdf', 'excel', 'word'] as const;

/**
 * Tool rows of the composer `+` toolkit menu, in kimi.ai order. Rows the catalog does
 * not list are not drawn: a menu entry that opens nothing is worse than a short menu.
 */
export const TOOLKIT_PLUGIN_IDS = [
  'pdf',
  'excel',
  'word',
  'tripo',
  'image-gen',
  'academic',
  'global-finance',
  'world-bank',
  'imf',
  'intl-orgs',
  'sec',
] as const;

/** kimi.ai `/plugins` section rail (Installed → Legal; overflow scrolls). */
export const PLUGIN_CATEGORIES: { id: PluginSectionId; labelKey: string }[] = [
  { id: 'installed', labelKey: 'plugins.cat.installed' },
  { id: 'featured', labelKey: 'plugins.cat.featured' },
  { id: 'finance', labelKey: 'plugins.cat.finance' },
  { id: 'productivity', labelKey: 'plugins.cat.productivity' },
  { id: 'creative', labelKey: 'plugins.cat.creative' },
  { id: 'threeD', labelKey: 'plugins.cat.threeD' },
  { id: 'developer', labelKey: 'plugins.cat.developer' },
  { id: 'research', labelKey: 'plugins.cat.research' },
  { id: 'legal', labelKey: 'plugins.cat.legal' },
];

/** Featured shelf is curated, not every non-installed plugin (live `/plugins`). */
export const FEATURED_PLUGIN_IDS = [
  'gmail',
  'calendar',
  'drive',
  'outlook',
  'teams',
  'figma',
  'slack',
  'notion',
  'github',
  'email',
] as const;

/** Cards visible before the "View …" overflow row (2 × 5 grid on 800px). */
export const PLUGIN_SECTION_VISIBLE = 10;
