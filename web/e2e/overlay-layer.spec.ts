/**
 * Слой поверх интерфейса в виджете (W8, баг-репорт «всё сломалось»).
 *
 * Контракт, который здесь зафиксирован:
 *
 * 1. Поповер, открытый из виджета, живёт В shadow root — там, где подключён
 *    `styles.css` через `adoptedStyleSheets`. В `document.body` у него нет ни
 *    одного правила: нативные рамки, склеенные подписи, дефолтный фокус-ринг.
 * 2. Стили не вытекают в страницу СЭД: в `document.body` не появляется ни одного
 *    узла виджета, `body` не получает классов, а хост-страница не меняет вид.
 * 3. Клик внутри открытой панели не закрывает её: `event.target` на границе
 *    shadow root ретаргетится на хост, поэтому проверка идёт по `composedPath()`.
 */
import { expect, test, type Page } from '@playwright/test';
import { defaultApi, openWidget, stubSessionSocket } from './fixtures';

const ASSISTANT_TAG = 'palatium-assistant';

async function openPluginsMenu(page: Page): Promise<void> {
  const server = defaultApi();
  await stubSessionSocket(page);
  await server.install(page);
  await openWidget(page);

  await page.getByRole('button', { name: 'Плагины', exact: true }).first().click();
  await expect(page.locator('.plugins-pop__menu')).toBeVisible();
}

test.describe('слой поповеров внутри виджета', () => {
  test('панель монтируется в shadow root и получает стили виджета', async ({ page }) => {
    await openPluginsMenu(page);

    const panel = page.locator('.plugins-pop__menu');
    const state = await panel.evaluate((node: HTMLElement) => {
      const style = getComputedStyle(node);
      return {
        inShadowRoot: node.getRootNode() instanceof ShadowRoot,
        // Признак, что применился `styles.css`: у `.plugins-pop__menu` есть радиус
        // и фон панели. Без стилей оба значения дефолтные — `0px` и прозрачный.
        borderRadius: style.borderRadius,
        background: style.backgroundColor,
        position: style.position,
      };
    });

    expect(state.inShadowRoot).toBe(true);
    expect(state.borderRadius).not.toBe('0px');
    expect(state.background).not.toBe('rgba(0, 0, 0, 0)');
    expect(state.position).toBe('fixed');
  });

  test('в документе хоста не появляется ни одного узла виджета', async ({ page }) => {
    await openPluginsMenu(page);

    const leaked = await page.evaluate(tag => {
      const host = document.querySelector(tag);
      return {
        // Ни одного класса виджета в light DOM: иначе это утечка стилей на СЭД.
        inBody:
          document.body.querySelector('.plugins-pop__menu, .kimi-modal, .project-menu__panel') !==
          null,
        hostHasShadow: host instanceof HTMLElement && host.shadowRoot !== null,
      };
    }, ASSISTANT_TAG);

    expect(leaked.inBody).toBe(false);
    expect(leaked.hostHasShadow).toBe(true);
  });

  test('клик по самой панели её не закрывает', async ({ page }) => {
    await openPluginsMenu(page);

    // Заголовок секции — не интерактивный элемент: клик по нему не должен
    // закрывать меню. До фикса `target` ретаргетился на хост, и панель исчезала.
    await page.locator('.plugins-pop__heading').first().click();
    await expect(page.locator('.plugins-pop__menu')).toBeVisible();

    // Клик снаружи по-прежнему закрывает — иначе панель «залипнет» навсегда.
    // Точка — свободный верхний угол ленты: панель прижата к композеру и его перекрывает.
    await page.locator('.transcript').click({ position: { x: 5, y: 5 } });
    await expect(page.locator('.plugins-pop__menu')).toHaveCount(0);
  });
});
