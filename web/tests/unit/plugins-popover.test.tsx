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
import type { PluginCardPayload } from '../../src/api/client';

const card = (id: string, name: string, state: 'use' | 'unavailable'): PluginCardPayload =>
  id === 'pdf'
    ? {
        id,
        name,
        description: `${name} tool`,
        kind: 'document_tool',
        area: 'productivity',
        status: 'installed',
        action: 'use',
        missing_credentials: [],
      }
    : {
        id,
        name,
        description: `${name} tool`,
        kind: 'connector',
        area: 'productivity',
        admin_configured: state === 'use',
        tools_ready: state === 'use',
        provider: 'google',
        connection: state === 'use' ? 'connected' : 'not_connected',
        action: state,
        missing_credentials:
          state === 'use'
            ? []
            : [
                {
                  key: 'GOOGLE_OAUTH_CLIENT_ID',
                  purpose: 'OAuth-клиент Google Cloud',
                  kind: 'deployment',
                  secret: true,
                },
              ],
        scopes: [],
        reason: state === 'use' ? null : 'not_configured',
      };

describe('plugins popover', () => {
  beforeEach(() => {
    setI18nLocale('ru-RU');
    resetPluginCatalogCache();
    listPlugins.mockReset();
    listPlugins.mockResolvedValue([
      card('pdf', 'PDF', 'use'),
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
