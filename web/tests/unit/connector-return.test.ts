import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { shellViewFromHash } from '../../src/lib/shellView';

/**
 * Возврат после OAuth: сервер уводит браузер на `/ui/?connector=…&connector_status=…#/plugins`.
 *
 * Контракт в двух частях, и обе проверяются здесь настоящим роутером:
 *  - `pathname` — куда смонтирован SPA (`/ui*` отдаёт `index.html`, presentation/app.py);
 *  - `hash` — какой вид открыть; `shellViewFromHash` читает только его.
 *
 * Раньше сервер отдавал `/ui/plugins?connector_status=connected` без hash. Роутер видел
 * пустой hash → `chat`, `PluginsPage` не монтировался, тост «подключено» не появлялся.
 * Один и тот же пример читает `tests/contract/test_connector_return_target.py`, поэтому
 * сервер и веб не могут разойтись незаметно.
 */
const contract = JSON.parse(
  readFileSync(
    resolve(__dirname, '../../../tests/contract/fixtures/connector_return_target.json'),
    'utf8'
  )
) as {
  default_target: string;
  example_return: string;
  mount_path: string;
  view: string;
  status_param: string;
  connector_param: string;
};

function parse(url: string): URL {
  return new URL(url, 'https://stand.example');
}

describe('connector return target', () => {
  it('opens the plugins view from the real callback URL', () => {
    const url = parse(contract.example_return);

    expect(shellViewFromHash(url.hash)).toBe(contract.view);
    expect(url.pathname.startsWith(contract.mount_path)).toBe(true);
  });

  it('keeps the machine status readable by PluginsPage', () => {
    const url = parse(contract.example_return);

    // `PluginsPage` читает `window.location.search`; статус во fragment до него не дойдёт.
    expect(url.searchParams.get(contract.status_param)).toBe('connected');
    expect(url.searchParams.get(contract.connector_param)).toBe('gmail');
  });

  it('default target resolves to the plugins view on its own', () => {
    const url = parse(contract.default_target);

    expect(shellViewFromHash(url.hash)).toBe(contract.view);
    expect(url.pathname.startsWith(contract.mount_path)).toBe(true);
    expect(url.search).toBe('');
  });

  it('the old path-only URL shows chat, which is the defect being guarded', () => {
    const url = parse('/ui/plugins?connector_status=connected');

    expect(url.hash).toBe('');
    expect(shellViewFromHash(url.hash)).toBe('chat');
  });
});
