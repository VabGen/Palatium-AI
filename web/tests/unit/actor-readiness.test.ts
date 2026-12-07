/**
 * Окно рукопожатия: пока актор неизвестен, виджет не создаёт данные.
 *
 * Проблемой была не лента, а запись: ход или файл, отправленный в `pending`,
 * уходил под сгенерированный `user-…` (lab dev-mint) либо падал в production-сборке,
 * где минтить некому, хотя host вот-вот ответит. Контракт: `pending` — не готов,
 * `connected`/`standalone` — готов (автономная сессия осознанно пишет под своим актором).
 */
import { describe, expect, it } from 'vitest';

import { isActorReady } from '../../src/lib/actorReadiness';

describe('isActorReady', () => {
  it('keeps the handshake window closed', () => {
    expect(isActorReady('pending')).toBe(false);
  });

  it('opens once the host answered', () => {
    expect(isActorReady('connected')).toBe(true);
  });

  it('opens for an autonomous session that will never get a host answer', () => {
    expect(isActorReady('standalone')).toBe(true);
  });
});
