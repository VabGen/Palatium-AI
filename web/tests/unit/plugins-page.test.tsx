/**
 * `/plugins` — витрина каталога (ADR-0043 S3/S4.0).
 *
 * Четыре дефекта, которые эти тесты закрывают:
 *  1. пустые разделы рисовались заголовками и вкладками в рельсе («остатки пунктов»);
 *  2. «Использовать» показывал тост «появится позже» вместо действия;
 *  3. «Установить» врал, что установка вот-вот случится, и ничего не объяснял;
 *  4. кнопка была одна на все состояния — «Недоступно» выглядело как «Установить».
 *
 * Поэтому проверяется поведение, а не разметка: разделы без карточек отсутствуют,
 * «Использовать» отдаёт носитель в чат, «Недоступно» не нажимается, а «Войти» и
 * «Переподключить» открывают диалог с точной причиной.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { listPlugins, startConnectorConnect, disconnectConnector } = vi.hoisted(() => ({
  listPlugins: vi.fn(),
  startConnectorConnect: vi.fn(),
  disconnectConnector: vi.fn(),
}));

vi.mock('../../src/api/client', () => ({
  listPlugins,
  startConnectorConnect,
  disconnectConnector,
}));

import { PluginsPage } from '../../src/components/PluginsPage';
import { setI18nLocale } from '../../src/i18n';
import { resetPluginCatalogCache } from '../../src/lib/usePluginCatalog';
import type { PluginCardPayload } from '../../src/api/client';

const installedCard: PluginCardPayload = {
  id: 'pdf',
  name: 'PDF',
  description: 'PDF document tool',
  kind: 'document_tool',
  area: 'productivity',
  status: 'installed',
  action: 'use',
  missing_credentials: [],
};

const unavailableCard: PluginCardPayload = {
  id: 'gmail',
  name: 'Gmail',
  description: 'Gmail management tool',
  kind: 'connector',
  area: 'productivity',
  admin_configured: false,
  tools_ready: false,
  provider: 'google',
  connection: 'not_connected',
  account_label: null,
  connected_at: null,
  expires_at: null,
  action: 'unavailable',
  missing_credentials: [
    {
      key: 'GOOGLE_OAUTH_CLIENT_ID',
      purpose: 'OAuth-клиент Google Cloud',
      kind: 'deployment',
      secret: true,
    },
    {
      key: 'GOOGLE_OAUTH_CLIENT_SECRET',
      purpose: 'Секрет OAuth-клиента',
      kind: 'deployment',
      secret: true,
    },
  ],
  scopes: ['openid', 'email', 'https://www.googleapis.com/auth/gmail.readonly'],
  reason: 'not_configured',
};

/** Администратор настроил клиент, пользователь ещё не входил. */
const signInCard: PluginCardPayload = {
  ...unavailableCard,
  admin_configured: true,
  action: 'sign_in',
  missing_credentials: [],
  reason: 'account_not_connected',
};

const reconnectCard: PluginCardPayload = {
  ...signInCard,
  connection: 'expired',
  action: 'reconnect',
  reason: 'session_expired',
};

/** Аккаунт подключён: карточка показывает бейдж, аккаунт и «Отключить». */
const connectedCard: PluginCardPayload = {
  ...signInCard,
  connection: 'connected',
  action: 'use',
  account_label: 'user@gmail.com',
  reason: null,
};

/** Ящик IMAP: администратор тут ни при чём, данные вводит пользователь. */
const mailboxCard: PluginCardPayload = {
  ...signInCard,
  id: 'email',
  name: 'Email',
  provider: '',
  admin_configured: null,
  action: 'connect_account',
  missing_credentials: [
    {
      key: 'IMAP_HOST',
      purpose: 'IMAP-сервер ящика: адрес и порт',
      kind: 'account',
      secret: false,
    },
  ],
  scopes: ['IMAP', 'SMTP'],
};

function renderPage(onUsePlugin?: (plugin: { id: string; name: string }) => void) {
  return render(
    <PluginsPage activeTab="plugins" onTabChange={() => {}} onUsePlugin={onUsePlugin} />
  );
}

/** Первая карточка с таким названием (PDF есть и в «Установленные», и в «Продуктивность»). */
function cardOf(name: string): HTMLElement {
  const title = screen.getAllByText(name)[0]!;
  return title.closest('article') as HTMLElement;
}

describe('plugins page', () => {
  beforeEach(() => {
    setI18nLocale('ru-RU');
    resetPluginCatalogCache();
    listPlugins.mockReset();
    startConnectorConnect.mockReset();
    window.history.replaceState(null, '', '/');
    listPlugins.mockResolvedValue([installedCard, unavailableCard]);
  });

  it('draws only the sections the catalog fills', async () => {
    renderPage();
    await screen.findAllByText('PDF');

    /* «Финансы», «3D», «Право» пусты в этом развёртывании — ни заголовка, ни вкладки. */
    expect(screen.queryByText('Финансы')).toBeNull();
    expect(screen.queryByText('3D')).toBeNull();
    expect(screen.queryByText('Право')).toBeNull();
    expect(screen.getAllByRole('tab').map(tab => tab.textContent)).toEqual([
      'Установленные',
      'Избранные',
      'Продуктивность',
    ]);
  });

  it('says so when the search matches nothing, instead of a blank column', async () => {
    renderPage();
    await screen.findAllByText('PDF');

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } });

    expect(await screen.findByText('Ничего не найдено')).toBeTruthy();
  });

  it('«Использовать» hands the document tool to the chat instead of promising later', async () => {
    const onUse = vi.fn();
    renderPage(onUse);
    await screen.findAllByText('PDF');

    fireEvent.click(within(cardOf('PDF')).getByRole('button', { name: 'Использовать' }));

    expect(onUse).toHaveBeenCalledWith(expect.objectContaining({ id: 'pdf' }));
  });

  it('«Недоступно» is a disabled button that names the administrator', async () => {
    renderPage();
    await screen.findAllByText('Gmail');

    const card = cardOf('Gmail');
    const button = within(card).getByRole('button', { name: 'Недоступно' });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(within(card).getByText(/Обратитесь к администратору/)).toBeTruthy();
  });

  it('«Войти» opens the connect dialog with the scopes it will ask for', async () => {
    listPlugins.mockResolvedValue([installedCard, signInCard]);
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Подключить' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Подключение «Gmail»')).toBeTruthy();
    expect(within(dialog).getByText('https://www.googleapis.com/auth/gmail.readonly')).toBeTruthy();
    /* Клиент настроен: имена env-ключей в диалоге не появляются вовсе. */
    expect(within(dialog).queryByText('GOOGLE_OAUTH_CLIENT_ID')).toBeNull();
  });

  it('the connect dialog sends the user to the provider, not to env docs', async () => {
    listPlugins.mockResolvedValue([installedCard, signInCard]);
    startConnectorConnect.mockRejectedValue(new Error('offline'));
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Подключить' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Войти через Google' }));

    await waitFor(() => expect(startConnectorConnect).toHaveBeenCalledWith('gmail'));
    /* Отказ не оставляет диалог «вечно загружающимся». */
    await waitFor(() => expect(within(dialog).queryByText('Открываем Google…')).toBeNull());
  });

  it('«Переподключить» is its own state, not a rename of «Войти»', async () => {
    listPlugins.mockResolvedValue([installedCard, reconnectCard]);
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Переподключить' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Доступ истёк/)).toBeTruthy();
  });

  it('a disabled «Недоступно» never opens a dialog', async () => {
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Недоступно' }));

    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('a connected card states it on the card: badge, account, use and disconnect', async () => {
    listPlugins.mockResolvedValue([installedCard, connectedCard]);
    const onUse = vi.fn();
    renderPage(onUse);
    await screen.findAllByText('Gmail');

    const card = cardOf('Gmail');
    expect(within(card).getByText('Подключено')).toBeTruthy();
    expect(within(card).getByText('Аккаунт: user@gmail.com')).toBeTruthy();
    fireEvent.click(within(card).getByRole('button', { name: 'Использовать' }));
    expect(onUse).toHaveBeenCalledWith(expect.objectContaining({ id: 'gmail' }));
    expect(within(card).getByRole('button', { name: 'Отключить' })).toBeTruthy();
  });

  it('«Отключить» asks first and only then calls the connector endpoint', async () => {
    listPlugins.mockResolvedValue([installedCard, connectedCard]);
    disconnectConnector.mockResolvedValue({ disconnected: true });
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Отключить' }));
    const dialog = await screen.findByRole('dialog');
    /* Подтверждение, а не мгновенный отзыв токена: «Назад» этого не отменит. */
    expect(disconnectConnector).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getAllByRole('button', { name: 'Отключить' })[0]!);
    await waitFor(() => expect(disconnectConnector).toHaveBeenCalledWith('gmail'));
  });

  it('the mailbox card stays honest: the form is not shipped, so the action is «Скоро»', async () => {
    listPlugins.mockResolvedValue([installedCard, mailboxCard]);
    renderPage();
    await screen.findAllByText('Email');

    fireEvent.click(within(cardOf('Email')).getByRole('button', { name: 'Подключить' }));

    const dialog = await screen.findByRole('dialog');
    /* Кнопка выключена: «Проверить снова» здесь ничего бы не изменило. */
    const soon = within(dialog).getByRole('button', { name: 'Скоро' });
    expect((soon as HTMLButtonElement).disabled).toBe(true);
    expect(within(dialog).getByText(/ещё не включён/)).toBeTruthy();
  });

  it('re-reads the URL after the provider redirect and shows the usable card', async () => {
    /* Тот самый адрес, который отдаёт callback: query + hash-вид «Плагины». */
    window.history.replaceState(null, '', '/?connector=gmail&connector_status=connected#/plugins');
    listPlugins.mockResolvedValue([
      installedCard,
      { ...signInCard, connection: 'connected', action: 'use', reason: null },
    ]);
    renderPage();
    await screen.findAllByText('Gmail');

    /* Статус убран из адреса: F5 не повторит «подключено» и не покажет тост снова. */
    expect(window.location.search).toBe('');
    expect(window.location.hash).toBe('#/plugins');
    expect(within(cardOf('Gmail')).getByRole('button', { name: 'Использовать' })).toBeTruthy();
  });

  it('keeps the account but says the tool is unpublished while the server is missing', async () => {
    listPlugins.mockResolvedValue([
      installedCard,
      {
        ...signInCard,
        tools_ready: false,
        connection: 'connected',
        action: 'unavailable',
        reason: 'tool_not_published',
      },
    ]);
    renderPage();
    await screen.findAllByText('Gmail');

    const card = cardOf('Gmail');
    expect(
      within(card).getByText('Аккаунт подключён, инструмент ещё не опубликован администратором')
    ).toBeTruthy();
    expect(
      (within(card).getByRole('button', { name: 'Скоро' }) as HTMLButtonElement).disabled
    ).toBe(true);
  });
});
