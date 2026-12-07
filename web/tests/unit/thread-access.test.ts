/**
 * 403 на чтении треда — это не «тред пустой», а «тред не наш» (ownership gate).
 *
 * Оба чтения (`GET /sessions/{id}/turns`, `GET /attachments?thread_id=`) намеренно
 * деградируют молча: рейл падает на строки сообщений, лента остаётся пустой. Но 403 —
 * единственный случай, когда молчание врёт: сообщения и файлы существуют и не
 * принадлежат текущему актору. Здесь защищается распознавание именно этого случая.
 */
import { describe, expect, it } from 'vitest';

import { ApiError } from '../../src/api/client';
import { isThreadAccessDenied } from '../../src/lib/threadAccess';

describe('isThreadAccessDenied', () => {
  it('treats the ownership gate refusal as a denial', () => {
    expect(isThreadAccessDenied(new ApiError(403, 'Not allowed to access this session'))).toBe(
      true
    );
  });

  it('keeps a missing thread a normal empty read', () => {
    // 404 — «такого треда нет»: первый ход ещё не создал сессию, пустой чат честный.
    expect(isThreadAccessDenied(new ApiError(404, 'Session not found'))).toBe(false);
  });

  it('does not turn transport and contract faults into a denial', () => {
    expect(isThreadAccessDenied(new ApiError(500, 'Internal Server Error'))).toBe(false);
    expect(isThreadAccessDenied(new Error('Failed to fetch'))).toBe(false);
    expect(isThreadAccessDenied(undefined)).toBe(false);
    expect(isThreadAccessDenied({ status: 403 })).toBe(false);
  });
});
