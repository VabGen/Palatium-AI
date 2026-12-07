/**
 * Browser capture script — mocked localStorage/fetch/prompt (no stand).
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const SCRIPT = resolve(__dirname, '../../../scripts/browser/edms_capture.console.js');

type CaptureApi = {
  run: (deps?: Record<string, unknown>) => Promise<Record<string, unknown>>;
  assertWhitelist: (method: string, pathTemplate: string) => void;
  MAX_REQUESTS: number;
};

function loadCapture(): CaptureApi {
  const g = globalThis as unknown as {
    __EDMS_CAPTURE_NO_AUTO__?: boolean;
    __EDMS_CAPTURE__?: CaptureApi;
  };
  g.__EDMS_CAPTURE_NO_AUTO__ = true;
  delete g.__EDMS_CAPTURE__;
  // Косвенный `(0, eval)` — единственный способ выполнить IIFE-скрипт консоли в
  // тесте; правило `no-eval` такой вызов не помечает, поэтому директива-подавление
  // здесь не нужна (лишняя директива сама становится предупреждением).
  (0, eval)(readFileSync(SCRIPT, 'utf8'));
  const api = g.__EDMS_CAPTURE__;
  if (!api) throw new Error('__EDMS_CAPTURE__ missing after eval');
  return api;
}

describe('edms_capture.console.js', () => {
  let logs: string[];

  beforeEach(() => {
    logs = [];
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('refuses empty token and does not fetch', async () => {
    const api = loadCapture();
    const fetchMock = vi.fn();
    await expect(
      api.run({
        origin: 'https://example.test',
        localStorage: { getItem: () => null },
        confirm: () => true,
        prompt: () => 'x',
        fetch: fetchMock,
        log: (...args: unknown[]) => {
          logs.push(args.map(String).join(' '));
        },
      })
    ).rejects.toThrow(/token is empty/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('throws on path outside whitelist before fetch', () => {
    const api = loadCapture();
    expect(() => api.assertWhitelist('DELETE', '/api/employee/me')).toThrow(/whitelist/i);
    expect(() => api.assertWhitelist('GET', '/api/hack')).toThrow(/whitelist/i);
  });

  it('cancel on confirm → zero fetches', async () => {
    const api = loadCapture();
    const fetchMock = vi.fn();
    const result = await api.run({
      origin: 'https://example.test',
      localStorage: { getItem: () => 'header.payload.sig' },
      confirm: () => false,
      fetch: fetchMock,
      log: () => undefined,
    });
    expect(result).toMatchObject({ cancelled: true });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('cancel on prompt → zero fetches', async () => {
    const api = loadCapture();
    const fetchMock = vi.fn();
    const result = await api.run({
      origin: 'https://example.test',
      localStorage: { getItem: (k: string) => (k === 'token' ? 'header.payload.sig' : null) },
      confirm: () => true,
      prompt: () => null,
      fetch: fetchMock,
      log: () => undefined,
    });
    expect(result).toMatchObject({ cancelled: true, reason: 'docId' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('happy path: ≤20 fetches, no Authorization/token in output or logs; skip 4–8 on full-search 404', async () => {
    const api = loadCapture();
    const calls: { url: string; init?: RequestInit }[] = [];
    // Minimal JWT-shaped token for probe decode (claims names only in output).
    const header = Buffer.from(JSON.stringify({ alg: 'HS256', typ: 'JWT' })).toString('base64url');
    const payload = Buffer.from(
      JSON.stringify({
        sub: '11111111-1111-4111-8111-111111111111',
        id: '11111111-1111-4111-8111-111111111111',
        orgId: '114',
        iat: 1_700_000_000,
        exp: 1_700_001_800,
      })
    ).toString('base64url');
    const token = `${header}.${payload}.sig`;

    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      const path = url.split('?')[0];
      if (path === '/api/full-search') {
        return new Response('missing', { status: 404, headers: { 'content-type': 'text/plain' } });
      }
      if (path === '/api/employee/me') {
        const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
        if (!auth) {
          return Response.json({ error: 'unauthorized' }, { status: 401 });
        }
        if (auth.includes('invalid.invalid.invalid')) {
          return Response.json({ error: 'bad' }, { status: 401 });
        }
        return Response.json({
          id: '11111111-1111-4111-8111-111111111111',
          orgId: '114',
          firstName: 'A',
          lastName: 'B',
        });
      }
      if (path.startsWith('/api/document/')) {
        return Response.json({ id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', status: 'REGISTERED' });
      }
      if (path === '/api/document') {
        return Response.json({
          number: 0,
          size: 5,
          numberOfElements: 0,
          hasNext: false,
          content: [],
        });
      }
      if (path === '/api/employee/search') {
        return Response.json({
          number: 0,
          size: 5,
          numberOfElements: 0,
          hasNext: false,
          content: [],
        });
      }
      return new Response('no', { status: 404 });
    });

    const prompts = ['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'contract', 'Иванов'];
    let promptI = 0;
    let confirms = 0;

    const capture = await api.run({
      origin: 'https://example.test',
      localStorage: {
        getItem: (k: string) => {
          if (k === 'token') return token;
          if (k === 'tokenId') return '11111111-1111-4111-8111-111111111111';
          return null;
        },
      },
      confirm: () => {
        confirms += 1;
        return true;
      },
      prompt: () => prompts[promptI++] ?? null,
      fetch: fetchMock,
      setTimeout: (fn: () => void) => {
        fn();
        return 0;
      },
      download: () => undefined,
      log: (...args: unknown[]) => {
        logs.push(args.map(String).join(' '));
      },
      now: () => new Date('2026-12-03T12:00:00Z'),
    });

    expect(confirms).toBe(2);
    expect(calls.length).toBeLessThanOrEqual(api.MAX_REQUESTS);
    // full-search follow-ups skipped → no ARCHIVE/ALL/true/false after first 404
    const fsUrls = calls.filter(c => c.url.startsWith('/api/full-search'));
    expect(fsUrls).toHaveLength(1);

    const dumped = JSON.stringify(capture);
    expect(dumped).not.toMatch(/Bearer\s+\S{8,}/i);
    expect(dumped).not.toContain(token);
    expect(logs.join('\n')).not.toContain(token);
    expect(logs.join('\n')).not.toMatch(/Bearer\s+eyJ/i);

    const names = (capture.requests as { name: string }[]).map(r => r.name);
    expect(names).toContain('employee_me');
    expect(names).not.toContain('full_search_archive');
    expect((capture._notes as string[]).some(n => n.includes('full-search unavailable'))).toBe(
      true
    );
  });
});
