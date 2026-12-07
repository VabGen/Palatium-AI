import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';

import { ProfileMenu } from '../../src/components/ProfileMenu';
import { KimiMenu } from '../../src/components/ui/KimiDropdown';
import { getI18nLocale, setI18nLocale, t } from '../../src/i18n';
import {
  DEFAULT_SETTINGS_PREFS,
  SETTINGS_PREFS_KEY,
  readSettingsPrefs,
} from '../../src/lib/settingsPrefs';
import { setLangOverride } from '../../src/runtime/store';
import { useAssistantRuntime } from '../../src/runtime/useRuntime';

/**
 * Быстрое переключение языка из меню профиля (kimi.ai «Язык»).
 *
 * Регрессия, которую этот тест держит: пункт «Язык» был заглушкой с тостом
 * «скоро», поэтому язык менялся только через Settings → Appearance, а клик по
 * меню только закрывал панель. Проверяем три вещи сразу: drill-down остаётся
 * внутри панели, выбор применяется синхронно (локаль + преф), и подписанные на
 * runtime компоненты перерисовываются на новом языке — без перезагрузки.
 */
function Harness() {
  useAssistantRuntime();
  return (
    <div>
      <span data-testid="lang-label">{t('sidebar.language')}</span>
      <KimiMenu label={t('sidebar.profile')} placement="top" trigger={<span>P</span>}>
        <ProfileMenu settingsLabel={t('sidebar.settings')} />
      </KimiMenu>
    </div>
  );
}

function openProfileMenu(): void {
  fireEvent.click(screen.getByRole('button', { name: t('sidebar.profile') }));
}

describe('profile menu quick language switch', () => {
  beforeEach(() => {
    localStorage.clear();
    setLangOverride(null);
    setI18nLocale('ru-RU');
  });

  it('keeps the panel open and shows both languages with the active one checked', () => {
    render(<Harness />);
    openProfileMenu();

    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(t('sidebar.language')) }));

    const menu = screen.getByRole('menu');
    const options = within(menu).getAllByRole('menuitemradio');
    expect(options.map(option => option.textContent)).toEqual([
      expect.stringContaining('Русский'),
      expect.stringContaining('English'),
    ]);
    expect(within(menu).getByRole('menuitemradio', { name: /Русский/ })).toHaveAttribute(
      'aria-checked',
      'true'
    );
    expect(within(menu).getByRole('menuitemradio', { name: /English/ })).toHaveAttribute(
      'aria-checked',
      'false'
    );
  });

  it('applies English immediately: locale, translations and the stored preference', () => {
    render(<Harness />);
    openProfileMenu();

    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(t('sidebar.language')) }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: /English/ }));

    expect(getI18nLocale()).toBe('en-US');
    expect(screen.getByTestId('lang-label').textContent).toBe('Language');
    expect(readSettingsPrefs().language).toBe('en');
    // Выбор — действие меню: панель закрывается, как у остальных пунктов.
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('returns to the root list without closing the panel', () => {
    render(<Harness />);
    openProfileMenu();

    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(t('sidebar.language')) }));
    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(t('sidebar.language')) }));

    expect(screen.getByRole('menuitem', { name: t('sidebar.settings') })).toBeInTheDocument();
  });

  it('keeps the stored prefs intact when only the language changes', () => {
    localStorage.setItem(
      SETTINGS_PREFS_KEY,
      JSON.stringify({ ...DEFAULT_SETTINGS_PREFS, theme: 'dark', preferredName: 'Анна' })
    );

    render(<Harness />);
    openProfileMenu();
    fireEvent.click(screen.getByRole('menuitem', { name: new RegExp(t('sidebar.language')) }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: /English/ }));

    const prefs = readSettingsPrefs();
    expect(prefs.theme).toBe('dark');
    expect(prefs.preferredName).toBe('Анна');
    expect(prefs.language).toBe('en');
  });
});
