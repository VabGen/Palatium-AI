/**
 * Поповер «Плагины» в composer (ADR-0043 S3).
 *
 * Дефект, который закрывает тест: строки «Установленные» были мёртвыми — инструмент
 * показан, нажать нечего. Теперь клик по подключённому отдаёт id в composer, а
 * «Установить» уводит на витрину, где объясняются требования коннектора.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { listPlugins } = vi.hoisted(() => ({ listPlugins: vi.fn() }));

vi.mock('../../src/api/client', () => ({ listPlugins }));

import { PluginsPopover } from '../../src/components/PluginsPopover';
import { setI18nLocale } from '../../src/i18n';
import { resetPluginCatalogCache } from '../../src/lib/usePluginCatalog';

const card = (id: string, name: string, status: 'installed' | 'unavailable') => ({
  id,
  name,
  description: `${name} tool`,
  kind: id === 'pdf' ? ('document_tool' as const) : ('connector' as const),
  area: 'productivity',
  status,
  missing_credentials:
    status === 'installed'
      ? []
      : [
          {
            key: 'GOOGLE_OAUTH_CLIENT_ID',
            purpose: 'OAuth-клиент Google Cloud',
            kind: 'deployment' as const,
            secret: true,
          },
        ],
  scopes: [],
  reason: status === 'installed' ? null : 'not_configured',
});

describe('plugins popover', () => {
  beforeEach(() => {
    setI18nLocale('ru-RU');
    resetPluginCatalogCache();
    listPlugins.mockReset();
    listPlugins.mockResolvedValue([
      card('pdf', 'PDF', 'installed'),
      card('calendar', 'Google Calendar', 'unavailable'),
    ]);
  });

  it('hands an installed tool to the composer instead of doing nothing', async () => {
    const onUsePlugin = vi.fn();
    render(<PluginsPopover onManage={() => {}} onUsePlugin={onUsePlugin} />);

    fireEvent.click(screen.getByRole('button', { name: 'Плагины' }));
    const row = await screen.findByRole('menuitem', { name: /PDF/ });
    fireEvent.click(row);

    expect(onUsePlugin).toHaveBeenCalledWith('pdf');
  });

  it('sends an installable connector to the shelf that explains it', async () => {
    const onManage = vi.fn();
    render(<PluginsPopover onManage={onManage} onUsePlugin={() => {}} />);

    fireEvent.click(screen.getByRole('button', { name: 'Плагины' }));
    const row = await screen.findByRole('menuitem', { name: /Google Calendar/ });
    fireEvent.click(row);

    expect(onManage).toHaveBeenCalled();
  });
});
