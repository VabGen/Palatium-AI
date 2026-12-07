import { useState } from 'react';
import toast from 'react-hot-toast';
import { t } from '../i18n';
import {
  IconCheck,
  IconChevronLeft,
  IconChevronRight,
  IconGlobe,
  IconHelp,
  IconInbox,
  IconInfo,
  IconSettings,
} from '../icons/kimiStroke';
import { LANGUAGE_CHOICES, activeLanguage, applyLanguage } from '../lib/language';

export type ProfileMenuProps = {
  /** Подпись «Настройки» приходит из `HistorySidebar` (единый источник). */
  settingsLabel: string;
  onOpenSettings?: () => void;
};

/**
 * Подвальное меню профиля (kimi.ai parity).
 *
 * «Язык» — не заглушка, а двухслойный пункт: строка показывает текущий язык и
 * раскрывает выбор прямо в панели меню. Выбор применяется сразу (преф + локаль)
 * и закрывает панель — это и есть быстрое переключение, без похода в Settings.
 *
 * Строки-переходы помечены `data-menu-keep-open`: `KimiMenu` иначе закрывает
 * панель на любой клик, и раскрыть выбор было бы невозможно.
 */
export function ProfileMenu({ settingsLabel, onOpenSettings }: ProfileMenuProps) {
  const [sheet, setSheet] = useState<'root' | 'language'>('root');

  if (sheet === 'language') {
    const language = activeLanguage();
    return (
      <div className="kimi-dd__sheet" role="group" aria-label={t('sidebar.language')}>
        <button
          type="button"
          role="menuitem"
          data-menu-keep-open
          className="kimi-dd__item kimi-dd__sheet-head"
          onClick={() => setSheet('root')}
        >
          <IconChevronLeft size={16} />
          <span className="kimi-dd__item-label">{t('sidebar.language')}</span>
        </button>
        {LANGUAGE_CHOICES.map(choice => {
          const isActive = choice.id === language;
          return (
            <button
              key={choice.id}
              type="button"
              role="menuitemradio"
              aria-checked={isActive}
              className={`kimi-dd__item kimi-dd__choice${isActive ? ' is-active' : ''}`}
              onClick={() => applyLanguage(choice.id)}
            >
              <span className="kimi-dd__choice-code">{choice.id.toUpperCase()}</span>
              <span className="kimi-dd__item-label">{choice.label}</span>
              {isActive ? <IconCheck size={16} className="kimi-dd__choice-check" /> : null}
            </button>
          );
        })}
      </div>
    );
  }

  const current = LANGUAGE_CHOICES.find(choice => choice.id === activeLanguage());

  return (
    <>
      <button
        type="button"
        className="kimi-dd__item"
        role="menuitem"
        onClick={() => toast(t('sidebar.comingSoon'))}
      >
        <IconInfo size={18} />
        <span className="kimi-dd__item-label">{t('sidebar.aboutUs')}</span>
      </button>
      <button
        type="button"
        className="kimi-dd__item kimi-dd__item--drill"
        role="menuitem"
        data-menu-keep-open
        onClick={() => setSheet('language')}
      >
        <IconGlobe size={18} />
        <span className="kimi-dd__item-label">{t('sidebar.language')}</span>
        <span className="kimi-dd__item-trail">{current?.label}</span>
        <IconChevronRight size={14} className="kimi-dd__item-chevron" />
      </button>
      <button
        type="button"
        className="kimi-dd__item"
        role="menuitem"
        onClick={() => toast(t('sidebar.comingSoon'))}
      >
        <IconInbox size={18} />
        <span className="kimi-dd__item-label">{t('sidebar.inbox')}</span>
      </button>
      <button
        type="button"
        className="kimi-dd__item"
        role="menuitem"
        onClick={() => toast(t('sidebar.comingSoon'))}
      >
        <IconHelp size={18} />
        <span className="kimi-dd__item-label">{t('sidebar.getHelp')}</span>
      </button>
      <button
        type="button"
        className="kimi-dd__item"
        role="menuitem"
        onClick={() => onOpenSettings?.()}
      >
        <IconSettings size={18} />
        <span className="kimi-dd__item-label">{settingsLabel}</span>
      </button>
    </>
  );
}
