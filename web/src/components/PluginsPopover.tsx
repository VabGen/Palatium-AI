import { useEffect, useId, useRef, useState } from 'react';
import { KimiGlyph } from '../icons/kimiNavGlyphs';
import {
  POPOVER_INSTALLED_PLUGIN_IDS,
  RECOMMENDED_PLUGIN_IDS,
  TRAY_PLUGIN_IDS,
} from '../lib/pluginLayout';
import type { PluginItem } from '../lib/pluginCatalog';
import { isUsable } from '../lib/pluginCatalog';
import { usePluginCatalog } from '../lib/usePluginCatalog';
import { PluginLogo } from './ui/PluginLogo';
import { PopoverSurface } from './ui/PopoverSurface';
import { t } from '../i18n';

export type PluginsPopoverProps = {
  onManage: () => void;
  /**
   * Клик по подключённому инструменту: он передаётся в composer так же, как строка
   * `+`-меню или «Использовать» на витрине. Без этого строки «Установленные» были
   * мёртвыми кнопками — popover показывал инструмент, но применить его было нельзя.
   */
  onUsePlugin: (id: string) => void;
  disabled?: boolean;
};

function pickPlugins(items: readonly PluginItem[], ids: readonly string[]): PluginItem[] {
  return ids
    .map(id => items.find(plugin => plugin.id === id))
    .filter((plugin): plugin is PluginItem => plugin !== undefined);
}

/**
 * Composer «Плагины» popover — kimi.ai `.kimi-popover`:
 * tray logos (Gmail/Drive/Calendar) + Recommended / Installed + Manage.
 * No «More plugins» dump — that lives on `/plugins`.
 *
 * Rows come from the deployment catalog, so a tray logo exists only if the connector is
 * something this server knows about (ADR-0043 S3).
 */
export function PluginsPopover({ onManage, onUsePlugin, disabled }: PluginsPopoverProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const catalog = usePluginCatalog();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const trayLogos = pickPlugins(catalog.items, TRAY_PLUGIN_IDS);
  const recommended = pickPlugins(catalog.items, RECOMMENDED_PLUGIN_IDS);
  const installed = pickPlugins(catalog.items, POPOVER_INSTALLED_PLUGIN_IDS).filter(isUsable);
  /* «Установить» здесь ведёт на витрину: там сказано, чего именно не хватает, и можно
     перепроверить реестр. Тост «появится позже» не отвечал на вопрос «почему». */
  const install = () => {
    setOpen(false);
    onManage();
  };

  const renderRows = (items: PluginItem[], installable: boolean) => (
    <ul className="plugins-pop__list">
      {items.map(plugin => (
        <li key={plugin.id}>
          <button
            type="button"
            className="plugins-pop__row icon-hover"
            role="menuitem"
            onClick={() => {
              if (installable) {
                install();
                return;
              }
              setOpen(false);
              onUsePlugin(plugin.id);
            }}
          >
            <PluginLogo id={plugin.id} name={plugin.name} accent={plugin.accent} size={18} />
            <span className="plugins-pop__name">{plugin.name}</span>
            {installable ? (
              <span className="plugins-pop__install">{t('plugins.install')}</span>
            ) : null}
          </button>
        </li>
      ))}
    </ul>
  );

  return (
    <div className="plugins-pop" ref={rootRef}>
      <button
        type="button"
        className={`composer-bar__btn icon-hover${open ? ' is-open' : ''}`}
        aria-label={t('composer.bar.plugins')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        disabled={disabled}
        onClick={() => setOpen(v => !v)}
      >
        <span className="plugins-pop__stack" aria-hidden>
          {trayLogos.map(plugin => (
            <PluginLogo
              key={plugin.id}
              id={plugin.id}
              name={plugin.name}
              accent={plugin.accent}
              size={20}
            />
          ))}
        </span>
        <span>{t('composer.bar.plugins')}</span>
      </button>
      <PopoverSurface
        open={open}
        rootRef={rootRef}
        gap={4}
        id={menuId}
        className="plugins-pop__menu"
        role="menu"
        onDismiss={() => setOpen(false)}
      >
        <div className="plugins-pop__scroll">
          <section className="plugins-pop__section" aria-label={t('plugins.recommended')}>
            <div className="plugins-pop__head">
              <h3 className="plugins-pop__heading">{t('plugins.recommended')}</h3>
            </div>
            {renderRows(recommended, true)}
          </section>
          <section className="plugins-pop__section" aria-label={t('plugins.installed')}>
            <div className="plugins-pop__head">
              <h3 className="plugins-pop__heading">{t('plugins.installed')}</h3>
            </div>
            {renderRows(installed, false)}
          </section>
        </div>
        <div className="plugins-pop__divider" />
        <button
          type="button"
          className="plugins-pop__manage icon-hover"
          role="menuitem"
          onClick={() => {
            setOpen(false);
            onManage();
          }}
        >
          <KimiGlyph name="managePlugins" size={14} />
          <span>{t('plugins.manage')}</span>
        </button>
      </PopoverSurface>
    </div>
  );
}
