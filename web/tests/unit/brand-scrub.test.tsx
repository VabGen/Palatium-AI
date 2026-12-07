import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { en, ru } from '../../src/i18n/messages';
import { CreateProjectPage } from '../../src/components/CreateProjectPage';
import { ThemePreview } from '../../src/components/ui/ThemePreview';

/**
 * Регрессия «остались подписи KIMI»: венечный вендор-бренд не должен попадать
 * в пользовательские строки и в артворк (папка на `/project/create`).
 * Ключи словаря исторические (`settings.notifications.kimi`) — проверяем значения.
 */
describe('public brand scrub', () => {
  it('ships no vendor wordmark in user-facing copy', () => {
    const offenders = [...Object.entries(ru), ...Object.entries(en)]
      .filter(([, value]) => /kimi/i.test(value))
      .map(([key]) => key);
    expect(offenders).toEqual([]);
  });

  it('draws the product name on the project folder, not a vendor mark', () => {
    const { container } = render(<CreateProjectPage onCreate={() => undefined} />);
    const mark = container.querySelector('.project-create__folder-mark-text');
    expect(mark?.textContent?.toLowerCase()).toBe('palatium');
    expect(container.textContent ?? '').not.toMatch(/kimi/i);
  });

  it('paints the theme cards with product artwork, not a vendor screenshot', () => {
    for (const scheme of ['light', 'system', 'dark'] as const) {
      const { container } = render(<ThemePreview scheme={scheme} />);
      // Растровый превью с «KIMI» в пикселях — источник утечки бренда.
      expect(container.querySelector('img')).toBeNull();
      // «Системная» карточка = два слоя (светлая половина + тёмная поверх),
      // поэтому кодовое слово дублируется, но всегда одно и то же.
      expect(container.textContent?.toLowerCase()).toMatch(
        scheme === 'system' ? /^(palatium){2}$/ : /^palatium$/
      );
      expect(container.innerHTML).not.toMatch(/kimi/i);
    }
  });
});
