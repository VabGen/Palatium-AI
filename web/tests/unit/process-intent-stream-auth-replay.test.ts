import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SED_EVENTS } from '@palatium/contract';

import { processIntentStream } from '../../src/api/client';
import { setAuthToken, setRuntimeMode } from '../../src/runtime/auth';
import { t } from '../../src/i18n';

/**
 * Шаг 1.8: `auth_required` — типизированный кадр, а не текст в ответе.
 *
 * Проверяется именно контракт повтора, а не «клиент не упал»:
 * 1. кадр с `turn_id` заставляет клиента один раз обновить токен у host;
 * 2. повтор уходит с тем же `turn_id` (сервер по нему снимает неудачный ход);
 * 3. второй `auth_required` не порождает третьего запроса — иначе это бесконечный
 *    цикл обновлений на каждый истёкший токен.
 */

function sse(events: Array<{ name: string; data: unknown }>): Response {
  const body = events
    .map(event => `event: ${event.name}\ndata: ${JSON.stringify(event.data)}\n\n`)
    .join('');
  return new Response(body, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

function okResult(): Response {
  return sse([{ name: 'result', data: { result: { answer: 'готово' } } }]);
}

describe('processIntentStream auth_required replay', () => {
  let posted: Array<Record<string, unknown>>;

  beforeEach(() => {
    posted = [];
    setRuntimeMode('host');
    setAuthToken('tok-1');
    // Host отвечает на TOKEN_REQUESTED новым Palatium JWT — как в реальном виджете.
    window.addEventListener(SED_EVENTS.TOKEN_REQUESTED, () => setAuthToken('tok-2'), { once: true });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setAuthToken(null);
    setRuntimeMode('standalone');
  });

  it('refreshes the token once and repeats the turn with the same turn id', async () => {
    const authFrames: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        posted.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>);
        if (posted.length === 1) {
          return sse([{ name: 'auth_required', data: { code: 'sed_token_missing', turn_id: 'turn-7' } }]);
        }
        return okResult();
      })
    );

    const result = await processIntentStream('кто я в СЭД?', 'thread-1', 'user-1', 'org-1', [], {
      onAuthRequired: turnId => authFrames.push(turnId),
    });

    expect(result).toMatchObject({ answer: 'готово' });
    expect(posted).toHaveLength(2);
    // Первый запрос — без id, его выдаёт клиент; повтор — с id из кадра.
    expect(posted[0]).not.toHaveProperty('turn_id');
    expect(posted[1]).toMatchObject({ turn_id: 'turn-7' });
    // Тот же текст: повтор не должен отправлять пользователю новое сообщение.
    expect(posted[1]?.text).toBe(posted[0]?.text);
    // Поверхность узнаёт о неудачном черновике до повтора, а не после.
    expect(authFrames).toEqual(['turn-7']);
  });

  it('does not loop when the replayed turn asks for auth again', async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      posted.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>);
      return sse([{ name: 'auth_required', data: { code: 'sed_unauthorized', turn_id: 'turn-7' } }]);
    });
    vi.stubGlobal('fetch', fetchMock);

    const failure = await processIntentStream('кто я в СЭД?', 'thread-1', 'user-1', 'org-1').catch(
      (reason: unknown) => reason
    );

    expect(postsCalledTwice()).toBe(true);
    expect((failure as Error).message).toBe(t('error.requestFailed'));

    function postsCalledTwice(): boolean {
      // Обновление токена — ровно один повтор; второй кадр не открывает третий запрос.
      return fetchMock.mock.calls.length === 2;
    }
  });
});
