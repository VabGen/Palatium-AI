/**
 * Матрица состояний виджета (W8) — явный артефакт вместо Storybook.
 *
 * Один источник истины: каждый кадр объявляет, ЧТО его вызывает (мок-ответы и
 * действия пользователя) и ЧТО он обязан показать (проверки). `state-matrix.spec.ts`
 * исполняет матрицу, `docs/embedded-assistant.md` §7 ссылается на неё как на
 * перечень состояний. Проза без исполнения дрейфует — здесь её нет.
 *
 * Полезные нагрузки берутся из `fixtures.ts`, а не пишутся здесь заново: форма
 * ответа описана в одном месте, поэтому изменение контракта правится один раз.
 *
 * Кадры покрывают обе оси, которые ломаются незаметно:
 *  - состояния, приходящие С СЕРВЕРА (pending/answer/error/HITL/memory/вложения);
 *  - состояния, задаваемые ХОСТОМ (`collapsed`, light theme).
 *
 * Проверки декларативны намеренно: их интерпретирует тест (`runCheck`), поэтому
 * матрицу можно читать как таблицу требований, не проваливаясь в код.
 */
import type { Page } from '@playwright/test';
import type { DialogTurnResponse } from '../src/types/contentDocument';
import type { Reply } from './mock-server';
import {
  E2E_PDF_BYTES,
  answerDocument,
  attachmentTicket,
  choiceCard,
  citedDocument,
  dialogTurn,
  formatterResult,
  quarantinedAttachment,
  readyAttachment,
  resolvedCard,
  stepUpChallenge,
  toolCard,
  uploadedAttachment,
  widgetDocument,
} from './fixtures';

/** Что проверить в кадре. Пустой селектор означает сам элемент `<palatium-assistant>`. */
export type Check =
  /** Текст элемента содержит подстроку. */
  | { kind: 'text'; selector: string; contains: string }
  | { kind: 'visible'; selector: string }
  | { kind: 'hidden'; selector: string }
  | { kind: 'count'; selector: string; count: number }
  /** Атрибут присутствует; `value` — если нужно точное значение. */
  | { kind: 'attr'; selector: string; name: string; value?: string }
  | { kind: 'disabled'; selector: string }
  /** CSS-переменная на элементе — так проверяется темизация и токены. */
  | { kind: 'cssVar'; selector: string; name: string; value: string }
  /** Ни одна видимая строка не осталась английской при `lang="ru"`. */
  | { kind: 'noEnglish' };

export type ApiScript = { key: string; replies: readonly Reply[] };

export type WidgetState = {
  /** Стабильный id кадра: идёт в имя теста и в таблицу состояний. */
  id: string;
  /** Заголовок по-человечески (для отчёта и документации). */
  title: string;
  /** Какое требование доказывает кадр — в одном предложении. */
  proves: string;
  /** Ответы API: ключи эндпоинтов из `mock-server.ts`. */
  api: readonly ApiScript[];
  /** История диалога для ветки hydrate; `undefined` — пустая. */
  turns?: readonly DialogTurnResponse[];
  /** Действия пользователя после загрузки (ввод, клики, файлы). */
  drive?: (page: Page) => Promise<void>;
  checks: readonly Check[];
};

/** Ответ есть, но приходит с задержкой — окно, в котором виден `pending`. */
const SLOW_MS = 1_500;

async function pickPdf(page: Page, name: string): Promise<void> {
  await page.locator('input[type=file]').setInputFiles({
    name,
    mimeType: 'application/pdf',
    buffer: E2E_PDF_BYTES,
  });
}

async function ask(page: Page, text: string): Promise<void> {
  // Именно `.composer-textarea`, а не `getByRole('textbox')`: в композере есть
  // ещё поле project id, и ролевой локатор стал неоднозначным (strict mode).
  await page.locator('.composer-textarea').fill(text);
  await page.getByRole('button', { name: 'Отправить сообщение' }).click();
}

export const STATE_MATRIX: readonly WidgetState[] = [
  {
    id: 'empty',
    title: 'Пустой диалог',
    proves:
      'Виджет поднимается сам (элемент смонтирован без host-контекста), показывает домашний композер и не даёт отправить пустое сообщение.',
    api: [],
    checks: [
      { kind: 'count', selector: '.msg', count: 0 },
      // Пустой экран — композер с домашним плейсхолдером: отдельного `h2` в
      // лендинге больше нет, поэтому проверяется то, что видит пользователь.
      {
        kind: 'attr',
        selector: '.composer-textarea',
        name: 'placeholder',
        value: 'Спросите что угодно или поручите задачу агенту…',
      },
      { kind: 'visible', selector: '.composer-capsule' },
      { kind: 'disabled', selector: '.send-btn' },
      // Пустой селектор = сам `<palatium-assistant>`: кадр доказывает, что виджет
      // смонтировался в автономном стенде (host-бейджа в standalone нет).
      { kind: 'visible', selector: '' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'history',
    title: 'Восстановленная история',
    proves: 'Диалог с сервера разворачивается в транскрипт, а не теряется при перезагрузке.',
    api: [],
    turns: [
      dialogTurn('user', 'Какие планы на сегодня', 1),
      dialogTurn('assistant', 'Три встречи', 2),
    ],
    checks: [
      { kind: 'count', selector: '.msg', count: 2 },
      { kind: 'text', selector: '.msg.user .bubble', contains: 'Какие планы на сегодня' },
      { kind: 'visible', selector: '.msg.assistant .block-paragraph' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'citations',
    title: 'Источники ответа',
    proves:
      'Якоря провайдера видны: один чип на источник раскрывает дословные цитаты, а неизвестная позиция честно называется неизвестной.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [{ json: formatterResult({ output: citedDocument() }) }],
      },
    ],
    drive: async page => {
      await ask(page, 'Что сказано про оплату?');
      await page.getByRole('button', { name: 'Договор.pdf' }).click();
    },
    checks: [
      { kind: 'count', selector: '.source-ref-button', count: 1 },
      { kind: 'attr', selector: '.source-ref-button', name: 'aria-expanded', value: 'true' },
      { kind: 'visible', selector: '.citation-panel' },
      { kind: 'text', selector: '.citation-quote', contains: 'Оплата в течение 5 рабочих дней.' },
      { kind: 'text', selector: '.citation-meta', contains: 'Стр. 2' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'pending',
    title: 'Запрос в работе',
    proves:
      'Пока агенты работают, в ленте орб + подпись фазы (без облака), а отправка заблокирована.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [{ delayMs: SLOW_MS, json: formatterResult({ output: answerDocument() }) }],
      },
    ],
    drive: async page => ask(page, 'Составь письмо'),
    checks: [
      { kind: 'visible', selector: '.thinking-indicator' },
      // Облака нет: индикатор стоит на месте аватара, а не внутри пузыря.
      { kind: 'count', selector: '.msg.is-waiting .bubble', count: 0 },
      { kind: 'count', selector: '.msg.is-waiting .avatar', count: 0 },
      // Подпись фазы видна и озвучивается (084).
      { kind: 'text', selector: '.msg.is-waiting [role="status"]', contains: 'Думаю' },
      { kind: 'visible', selector: '.thinking-indicator__label' },
      {
        kind: 'attr',
        selector: '.thinking-indicator canvas',
        name: 'aria-hidden',
        value: 'true',
      },
      { kind: 'disabled', selector: '.send-btn' },
      { kind: 'text', selector: '.msg.user .bubble', contains: 'Составь письмо' },
    ],
  },
  {
    id: 'answer',
    title: 'Ответ агента',
    proves:
      'Структурированный ответ рендерится блоками в ленте и не превращается в артефакт по массе.',
    api: [{ key: 'intents.process.stream', replies: [{ json: formatterResult() }] }],
    drive: async page => ask(page, 'Составь письмо'),
    checks: [
      { kind: 'visible', selector: '.msg.assistant .block-paragraph' },
      { kind: 'visible', selector: '.msg.assistant .kv-row' },
      // Kimi Work: the answer body is not a built object — no artifact card.
      { kind: 'count', selector: '.answer-file-card', count: 0 },
      // Действия ответа живут под ответом (панель артефакта их не дублирует):
      // оценка — по имени, экспорт — меню рядом с ней (ADR 0006 §2).
      { kind: 'visible', selector: '.msg.assistant .msg-actions [aria-label="Ответ полезен"]' },
      { kind: 'visible', selector: '.msg.assistant .msg-actions [aria-label="Скачать ответ"]' },
      { kind: 'hidden', selector: '.thinking-indicator' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'artifact.widget',
    title: 'Артефакт-виджет',
    proves:
      'Карточка артефакта — указатель на внешний объект; панель открывается по клику и показывает объект, а не копию ответа.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [{ json: formatterResult({ output: widgetDocument() }) }],
      },
    ],
    drive: async page => {
      await ask(page, 'Сделай дашборд входящих');
      await page.getByRole('button', { name: 'Открыть артефакт' }).click();
    },
    checks: [
      { kind: 'visible', selector: '.artifact-pane .widget-embed--pane' },
      { kind: 'count', selector: '.artifact-pane .block-paragraph', count: 0 },
      // Панель — объект, а не второй экран ответа: ни прозы, ни адреса-указателя
      // (`ref_id`), ни действий над текстом ответа.
      { kind: 'count', selector: '.artifact-pane .widget-ref', count: 0 },
      { kind: 'count', selector: '.artifact-pane .msg-actions', count: 0 },
      { kind: 'visible', selector: '.side-console-resizer__hit' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'error.server',
    title: 'Ошибка сервера',
    proves: '5xx не глотается: пользователь видит причину, а не пустой ответ.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [{ status: 503, json: { detail: 'LiteLLM недоступен' } }],
      },
    ],
    drive: async page => ask(page, 'Составь письмо'),
    checks: [
      { kind: 'text', selector: '.msg-error', contains: 'LiteLLM недоступен' },
      // Ход закончился ошибкой: у ответа нет панели действий (только текст причины).
      { kind: 'count', selector: '.msg.assistant .msg-actions', count: 0 },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'hitl.choice',
    title: 'HITL: выбор варианта',
    proves: 'Карточка выбора — кликабельные карточки с ролью group, а не текстовый список.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [{ json: formatterResult({ output: null, hitl_cards: [choiceCard()] }) }],
      },
    ],
    drive: async page => ask(page, 'Какой тон письма?'),
    checks: [
      { kind: 'visible', selector: '.hitl-card' },
      { kind: 'text', selector: '.hitl-kicker', contains: 'Выберите один вариант' },
      { kind: 'count', selector: '.hitl-options button', count: 2 },
      { kind: 'attr', selector: '.hitl-options', name: 'aria-label', value: 'Варианты' },
      // Подсказка — sr-only (карточки и так кликабельны), но она должна быть в DOM.
      { kind: 'text', selector: '.hitl-card .sr-only', contains: 'Нажмите одну из карточек' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'hitl.step-up',
    title: 'HITL: инструмент через step-up',
    proves:
      'Необратимое действие требует step-up: карточка не отправляет запрос без подтверждения.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [
          {
            json: formatterResult({
              output: answerDocument('Черновик готов к отправке.'),
              hitl_cards: [toolCard()],
            }),
          },
        ],
      },
      { key: 'hitl.step-up', replies: [{ json: stepUpChallenge() }] },
      {
        key: 'hitl.respond',
        replies: [
          {
            json: {
              resolve: { card: resolvedCard('formal'), replayed: false, message: 'ok' },
            },
          },
        ],
      },
    ],
    drive: async page => {
      await ask(page, 'Отправь письмо');
      await page.getByRole('button', { name: 'Отправить', exact: true }).click();
      await page.locator('.hitl-step-up-input').fill('idp.jwt.assertion');
      await page.locator('.hitl-step-up-form button.action-primary').click();
    },
    checks: [
      // После резолва карточка уходит; ответ остаётся в ленте (проза — не артефакт).
      { kind: 'hidden', selector: '.hitl-card' },
      { kind: 'hidden', selector: '.hitl-step-up-form' },
      { kind: 'visible', selector: '.msg.assistant .block-paragraph' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'hitl.respond-error',
    title: 'HITL: карточка просрочена',
    proves: '410 от карточки переводится в понятный текст, а не показывается как HTTP-код.',
    api: [
      {
        key: 'intents.process.stream',
        replies: [{ json: formatterResult({ output: null, hitl_cards: [choiceCard()] }) }],
      },
      { key: 'hitl.respond', replies: [{ status: 410, json: { detail: 'card expired' } }] },
    ],
    drive: async page => {
      await ask(page, 'Какой тон?');
      // Выбор — радиогруппа, а не кнопки: роль элемента часть контракта.
      await page.getByRole('radio', { name: 'Официальный' }).click();
    },
    checks: [
      { kind: 'text', selector: '.msg-error', contains: 'Срок действия карточки истёк.' },
      { kind: 'visible', selector: '.hitl-options' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'memory.clear',
    title: 'Память: очистка через HITL',
    proves:
      'Мутация памяти не происходит напрямую: Settings просит карточку, а стирание подтверждает человек.',
    api: [
      {
        key: 'memory.clear',
        replies: [{ json: choiceCard({ title: 'Очистить всю память?' }) }],
      },
    ],
    drive: async page => {
      // Футер рейла лежит вне вьюпорта стэнда: событие шлём на сам триггер меню,
      // иначе Playwright отказывается кликать по невидимой области.
      await page.locator('.history-sidebar__profile-row button').dispatchEvent('click');
      await page.getByRole('menuitem', { name: 'Настройки' }).click();
      await page.getByRole('button', { name: 'Память чата' }).click();
      await page.getByRole('button', { name: 'Очистить память' }).click();
      await page.getByRole('button', { name: 'Продолжить' }).click();
    },
    checks: [
      {
        kind: 'text',
        selector: '.msg.assistant .block-paragraph',
        contains: 'Очистка памяти ожидает подтверждения',
      },
      { kind: 'visible', selector: '.hitl-card' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'attachment.ready',
    title: 'Вложение готово',
    proves: 'Файл проходит init → upload → complete и уходит в запрос как attachment_ids.',
    api: [
      { key: 'attachments.init', replies: [{ json: attachmentTicket() }] },
      { key: 'attachments.content', replies: [{ json: uploadedAttachment() }] },
      { key: 'attachments.complete', replies: [{ json: readyAttachment() }] },
      {
        // Список файлов треда — серверный (ADR-0040): готовый файл виден и там.
        key: 'attachments.list',
        replies: [{ json: { thread_id: 'thread-e2e', items: [readyAttachment()] } }],
      },
      { key: 'intents.process.stream', replies: [{ json: formatterResult() }] },
    ],
    drive: async page => {
      await pickPdf(page, 'dogovor.pdf');
      await page.locator('.attachment-chip.is-ready').waitFor();
      await ask(page, 'Что в договоре?');
    },
    checks: [
      { kind: 'text', selector: '.msg.user .user-file-list', contains: 'dogovor.pdf' },
      // Чипы снимаются после отправки: файл уже в этом ходе, повторно он не уедет.
      { kind: 'hidden', selector: '.attachment-chip' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'attachment.refused',
    title: 'Вложение отклонено',
    proves: 'Отказ пайплайна виден пользователю с причиной — файл не «исчезает молча».',
    api: [
      { key: 'attachments.init', replies: [{ json: attachmentTicket() }] },
      { key: 'attachments.content', replies: [{ json: uploadedAttachment('virus.pdf') }] },
      {
        key: 'attachments.complete',
        replies: [{ json: quarantinedAttachment('malware_detected') }],
      },
    ],
    drive: async page => {
      await pickPdf(page, 'virus.pdf');
      await page.locator('.attachment-chip.is-failed').waitFor();
    },
    checks: [
      {
        kind: 'text',
        selector: '.attachment-chip .attachment-size',
        contains: 'обнаружено вредоносное ПО',
      },
      { kind: 'count', selector: '.attachment-chip', count: 1 },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'collapsed',
    title: 'Свёрнутая панель',
    proves:
      'close()/open() переключают состояние, отражают его в `[collapsed]` и не теряют диалог.',
    api: [],
    drive: async page => {
      await page.getByRole('button', { name: 'close()' }).click();
      await page.locator('.launcher').waitFor();
    },
    checks: [
      { kind: 'attr', selector: '', name: 'collapsed' },
      { kind: 'visible', selector: '.launcher' },
      { kind: 'hidden', selector: '.shell' },
      { kind: 'noEnglish' },
    ],
  },
  {
    id: 'theme.light',
    title: 'Светлая тема (opt-in хоста)',
    proves:
      'Тема объявлена атрибутом `data-theme` на хосте (по умолчанию light), а не системной настройкой пользователя.',
    api: [],
    // Стендовая кнопка «Тема: светлая» снимает атрибут: на загруженном хосте он уже
    // выставлен виджетом (`ensureDefaultTheme`), поэтому кадр фиксирует это состояние.
    checks: [
      // Токены объявлены на хосте виджета (Shadow DOM), как и сам `data-theme`.
      { kind: 'cssVar', selector: '', name: '--bg', value: '#fbfaf9' },
      { kind: 'attr', selector: '', name: 'data-theme', value: 'light' },
      { kind: 'noEnglish' },
    ],
  },
];

/** Идентификатор кадра — в имя теста, чтобы падение читалось без открытия файла. */
export function stateId(state: WidgetState): string {
  return `${state.id} — ${state.title}`;
}
