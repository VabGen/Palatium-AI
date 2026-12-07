/**
 * Геометрия ленты сообщений (W8, баг-репорт «форма выбора ломает вёрстку»).
 *
 * Что здесь зафиксировано и почему это контракт, а не вкус:
 *
 * 1. Появление HITL-карточки не двигает СТРАНИЦУ ХОСТА. Виджет живёт в панели
 *    СЭД, которая выше своего окна; `Element.scrollIntoView()` прокручивает и
 *    документ хоста, поэтому лента «уезжала» вверх вместе с шапкой, композер
 *    оказывался ниже сгиба, а панель выглядела пустым белым листом.
 * 2. Лента прижимается к последнему сообщению: карточка выбора обязана быть
 *    видна целиком, иначе выбрать вариант физически нельзя.
 * 3. Кнопка «к последнему» — состояние, а не постоянный элемент: на дне ленты её
 *    нет (нулевой сентинел на границе content-box давал ложное «не внизу»).
 * 4. Вход сообщения — анимация, а не условие видимости: отменённая анимация не
 *    имеет права оставить ленту прозрачной («белый экран»).
 */
import { expect, test, type Page } from '@playwright/test';
import {
  choiceCard,
  defaultApi,
  dialogTurn,
  formatterResult,
  openWidget,
  stubSessionSocket,
} from './fixtures';
import type { ContentBlock, ContentDocument } from '../src/types/contentDocument';

/** Ответ, при котором лента гарантированно выше вьюпорта. */
function capabilitiesAnswer(): ContentDocument {
  const blocks: ContentBlock[] = [
    { type: 'paragraph', text: 'Я — Palatium AI. Я могу:' },
    {
      type: 'kv',
      items: [
        {
          label: 'Документы',
          value: 'Работать с документами: читать файлы (включая сканы) и отвечать по содержимому',
        },
        { label: 'Ответы', value: 'Отвечать по вашим данным, не выдумывая факты' },
        { label: 'Память', value: 'Запоминать договорённости после подтверждения' },
        { label: 'Задачи', value: 'Составлять письма, планы и короткие справки' },
        { label: 'Файлы', value: 'Готовить выгрузки и вложения к ответу' },
      ],
    },
    { type: 'paragraph', text: 'Что выберете?' },
  ];
  return {
    schema_version: 1,
    locale: 'ru-RU',
    title: 'Возможности',
    blocks,
    actions: [],
    meta: { confidence: 0.9, requires_review: false, source_refs: [] },
  };
}

const TURNS = [
  dialogTurn('assistant', 'Как к тебе обращаться?', 1),
  dialogTurn('user', 'антон', 2),
  dialogTurn('assistant', 'Принято, Антон. Чем могу помочь?', 3),
  dialogTurn('user', 'а тебя как', 4),
  dialogTurn('assistant', 'Я — Palatium AI. Я могу помочь с документами и вопросами.', 5),
  dialogTurn('user', 'расскажи подробнее', 6),
  dialogTurn('assistant', 'Конечно. Вот что я умею.', 7),
  dialogTurn('user', 'предложи темы для выбора', 8),
];

/**
 * Панель хоста выше окна и прокручена к виджету — как страница СЭД, в которую он
 * встроен. Возвращает исходный `scrollTop`: если виджет уводит документ хоста,
 * значение изменится, и это ловится сравнением, а не «на глаз».
 *
 * Высота элемента виджета не меняется (`height: 100%` от `.stand-host`), поэтому
 * shell по-прежнему занимает вьюпорт — меняется только страница вокруг него.
 */
async function hostPageScrolledToWidget(page: Page): Promise<number> {
  await page.evaluate(() => {
    const spacer = document.createElement('div');
    spacer.id = 'host-spacer';
    spacer.style.height = '600px';
    document.body.prepend(spacer);
    window.scrollTo({ top: 600, behavior: 'instant' as ScrollBehavior });
  });
  return page.evaluate(() => Math.round(document.scrollingElement?.scrollTop ?? 0));
}

async function arrangeChatWithChoice(page: Page): Promise<{ hostScrollTop: number }> {
  const server = defaultApi();
  server.always('sessions.turns', { json: { items: TURNS } });
  server.reply('intents.process.stream', {
    json: formatterResult({
      output: capabilitiesAnswer(),
      hitl_cards: [
        choiceCard({
          title: 'Выбор темы',
          body: '',
          options: [
            {
              action_id: 'joke',
              label: 'Расскажи анекдот',
              kind: 'custom',
              style: 'secondary',
              action_token: 'tok-joke',
            },
            {
              action_id: 'facts',
              label: 'Интересные факты',
              kind: 'custom',
              style: 'secondary',
              action_token: 'tok-facts',
            },
            {
              action_id: 'ideas',
              label: 'Творческие идеи',
              kind: 'custom',
              style: 'secondary',
              action_token: 'tok-ideas',
            },
            {
              action_id: 'tech',
              label: 'Технологии',
              kind: 'custom',
              style: 'secondary',
              action_token: 'tok-tech',
            },
          ],
        }),
      ],
    }),
  });
  await stubSessionSocket(page);
  await server.install(page);
  await openWidget(page);
  const hostScrollTop = await hostPageScrolledToWidget(page);

  await page.locator('.composer-textarea').fill('предложи темы для выбора');
  // Enter, а не клик: клик Playwright сам прокручивает хост к кнопке отправки,
  // и тогда «страница не сдвинулась» проверяло бы не карточку, а действие клика.
  await page.locator('.composer-textarea').press('Enter');
  await expect(page.locator('.hitl-card')).toBeVisible();
  // Лента доезжает плавно (`scroll-behavior: smooth`) — ждём устойчивого положения.
  await expect.poll(() => transcriptState(page)).toMatchObject({ atBottom: true });
  return { hostScrollTop };
}

type TranscriptState = {
  atBottom: boolean;
  scrollTop: number;
  pageScrollTop: number;
  cardVisible: boolean;
};

/**
 * Метрики ленты — через локаторы Playwright, а не `document.querySelector`:
 * виджет живёт в Shadow DOM, и `document` внутри `page.evaluate` его не видит.
 */
async function transcriptState(page: Page): Promise<TranscriptState> {
  const transcript = page.locator('.transcript');
  const card = page.locator('.hitl-card');
  const metrics = await transcript.evaluate((element: HTMLElement) => ({
    atBottom: element.scrollHeight - element.clientHeight - element.scrollTop <= 8,
    scrollTop: Math.round(element.scrollTop),
    pageScrollTop: Math.round(document.scrollingElement?.scrollTop ?? 0),
  }));
  const box = await transcript.boundingBox();
  const cardBox = await card.boundingBox();
  const cardVisible =
    box !== null &&
    cardBox !== null &&
    cardBox.y >= box.y - 1 &&
    cardBox.y + cardBox.height <= box.y + box.height + 1;
  return { ...metrics, cardVisible };
}

/** Документ хоста действительно прокручиваем — иначе проверка «не сдвинулось» пустая. */
async function hostIsScrollable(page: Page): Promise<boolean> {
  return page.evaluate(() => {
    const scrollable = document.scrollingElement;
    return scrollable !== null && scrollable.scrollHeight > scrollable.clientHeight + 100;
  });
}

test.describe('лента сообщений и HITL-карточка', () => {
  test('карточка выбора прокручивает ленту, а не страницу хоста', async ({ page }) => {
    const { hostScrollTop } = await arrangeChatWithChoice(page);

    // Предусловие теста: страница хоста выше окна и уже прокручена к виджету, значит
    // `scrollIntoView` мог бы её сдвинуть. Без этого проверка ниже ничего не доказывала бы.
    expect(hostScrollTop).toBe(600);
    expect(await hostIsScrollable(page)).toBe(true);

    const state = await transcriptState(page);
    // Страница хоста осталась там, где её оставили: иначе шапка и композер уезжают.
    expect(state.pageScrollTop).toBe(hostScrollTop);
    expect(state.atBottom).toBe(true);
    expect(state.cardVisible).toBe(true);
  });

  test('кнопка «к последнему» появляется только когда лента отведена вверх', async ({ page }) => {
    await arrangeChatWithChoice(page);

    // На дне ленты кнопки нет: она не должна висеть над композером как постоянный элемент.
    await expect(page.locator('.scroll-bottom-fab')).toHaveCount(0);

    await page.locator('.transcript').evaluate(element => {
      element.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
    });
    await expect(page.locator('.scroll-bottom-fab')).toHaveCount(1);

    await page.locator('.scroll-bottom-fab').click();
    await expect.poll(() => transcriptState(page)).toMatchObject({ atBottom: true });
    await expect(page.locator('.scroll-bottom-fab')).toHaveCount(0);
  });

  test('сообщение остаётся видимым, если анимация входа отменена', async ({ page }) => {
    const server = defaultApi();
    server.reply('intents.process.stream', {
      json: { task_id: 'task-1', output: capabilitiesAnswer() },
    });
    await stubSessionSocket(page);
    await server.install(page);
    await openWidget(page);

    await page.locator('.composer-textarea').fill('Составь письмо');
    await page.locator('.send-btn').click();
    await expect(page.locator('.msg.assistant:not(.pending)')).toHaveCount(1);

    // Пользователь видит ответ даже там, где анимацию отменили (смена вкладки,
    // отключённое движение, композитор): непрозрачность не должна зависеть от неё.
    const opacity = await page.locator('.msg.assistant:not(.pending)').evaluate(element => {
      for (const animation of element.getAnimations()) animation.cancel();
      return getComputedStyle(element).opacity;
    });
    expect(opacity).toBe('1');
  });
});
