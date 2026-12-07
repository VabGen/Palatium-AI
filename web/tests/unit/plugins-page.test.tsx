/**
 * `/plugins` — витрина каталога (ADR-0043 S3).
 *
 * Три дефекта, которые эти тесты закрывают:
 *  1. пустые разделы рисовались заголовками и вкладками в рельсе («остатки пунктов»);
 *  2. «Использовать» показывал тост «появится позже» вместо действия;
 *  3. «Установить» врал, что установка вот-вот случится, и ничего не объяснял.
 *
 * Поэтому проверяется поведение, а не разметка: разделы без карточек отсутствуют,
 * «Использовать» отдаёт носитель в чат, «Установить» называет недостающие ключи и умеет
 * перепроверить реестр.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { listPlugins } = vi.hoisted(() => ({ listPlugins: vi.fn() }));

vi.mock('../../src/api/client', () => ({ listPlugins }));

import { PluginsPage } from '../../src/components/PluginsPage';
import { setI18nLocale } from '../../src/i18n';
import { resetPluginCatalogCache } from '../../src/lib/usePluginCatalog';

const installedCard = {
  id: 'pdf',
  name: 'PDF',
  description: 'PDF document tool',
  kind: 'document_tool' as const,
  area: 'productivity',
  status: 'installed' as const,
  missing_credentials: [],
  scopes: [],
  reason: null,
};

const connectorCard = {
  id: 'gmail',
  name: 'Gmail',
  description: 'Gmail management tool',
  kind: 'connector' as const,
  area: 'productivity',
  status: 'unavailable' as const,
  missing_credentials: [
    {
      key: 'GOOGLE_OAUTH_CLIENT_ID',
      purpose: 'OAuth-клиент Google Cloud',
      kind: 'deployment' as const,
      secret: true,
    },
    {
      key: 'GOOGLE_OAUTH_CLIENT_SECRET',
      purpose: 'Секрет OAuth-клиента',
      kind: 'deployment' as const,
      secret: true,
    },
  ],
  scopes: ['https://www.googleapis.com/auth/gmail.modify'],
  reason: 'not_configured',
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
    listPlugins.mockResolvedValue([installedCard, connectorCard]);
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

  it('«Установить» explains what is missing instead of a dead toast', async () => {
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Установить' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Подключение «Gmail»')).toBeTruthy();
    expect(within(dialog).getByText('GOOGLE_OAUTH_CLIENT_ID')).toBeTruthy();
    expect(within(dialog).getByText('GOOGLE_OAUTH_CLIENT_SECRET')).toBeTruthy();
    expect(within(dialog).getByText('https://www.googleapis.com/auth/gmail.modify')).toBeTruthy();
  });

  it('«Проверить снова» re-reads the registry and flips the card to usable', async () => {
    renderPage();
    await screen.findAllByText('Gmail');

    fireEvent.click(within(cardOf('Gmail')).getByRole('button', { name: 'Установить' }));
    await screen.findByRole('dialog');

    listPlugins.mockResolvedValue([
      installedCard,
      { ...connectorCard, status: 'installed', missing_credentials: [] },
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Проверить снова' }));

    await waitFor(() => expect(listPlugins).toHaveBeenCalledTimes(2));
    const dialog = screen.getByRole('dialog');
    await within(dialog).findByText('«Gmail» подключён — можно пользоваться');
    expect(within(dialog).getByRole('button', { name: 'Использовать' })).toBeTruthy();
  });
});
