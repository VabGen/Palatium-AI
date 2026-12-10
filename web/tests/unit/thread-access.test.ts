/**
 * 403 на чтении треда — это не «тред пустой», а «тред не наш» (ownership gate).
 *
 * Оба чтения (`GET /sessions/{id}/turns`, `GET /attachments?thread_id=`) намеренно
 * деградируют молча: рейл падает на строки сообщений, лента остаётся пустой. Но 403 —
 * единственный случай, когда молчание врёт: сообщения и файлы существуют и не
 * принадлежат текущему актору. Здесь защищается распознавание именно этого случая.
 *
 * Распознаётся **машинный код**, а не статус: за обратным прокси 403 приходит и от
 * WAF/CSRF-гарда, который треда не видел вовсе, и объявить это «сервер закрыл доступ
 * к диалогу» — ложное утверждение о чужой системе (F29).
 */
import { describe, expect, it } from 'vitest';

import { ApiError } from '../../src/api/client';
import { serverReasonCopy } from '../../src/lib/serverReasons';
import { isThreadAccessDenied, SESSION_ACCESS_DENIED } from '../../src/lib/threadAccess';

describe('isThreadAccessDenied', () => {
  it('treats the ownership gate refusal as a denial', () => {
    expect(
      isThreadAccessDenied(new ApiError(403, 'Нет доступа к этому диалогу.', SESSION_ACCESS_DENIED))
    ).toBe(true);
  });

  it('does not turn a proxy/WAF 403 into a denial', () => {
    // Тело чужое (HTML/проза прокси) → кода из нашего словаря нет → барьер не рисуется.
    expect(isThreadAccessDenied(new ApiError(403, 'Forbidden'))).toBe(false);
    expect(isThreadAccessDenied(new ApiError(403, 'Request blocked by WAF rule 942100'))).toBe(
      false
    );
    expect(isThreadAccessDenied(new ApiError(403, ''))).toBe(false);
  });

  it('does not turn another refusal code into a thread denial', () => {
    // Другой 403 из нашего же словаря — это другой факт, и у него своя копия.
    expect(
      isThreadAccessDenied(new ApiError(403, 'Код-исполнение отключено.', 'code_execute_disabled'))
    ).toBe(false);
    expect(
      isThreadAccessDenied(new ApiError(403, 'Нет доступа к этой памяти.', 'memory_scope_denied'))
    ).toBe(false);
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
    // Duck-typed копия со статусом и кодом — не ApiError: решение принимается по типу.
    expect(isThreadAccessDenied({ status: 403, code: SESSION_ACCESS_DENIED })).toBe(false);
  });
});

describe('SESSION_ACCESS_DENIED token', () => {
  it('is the token the catalog translates (not a token printed at a person)', () => {
    // Один литерал в `threadAccess.ts`, ключ карты — в `serverReasons.ts`; пара
    // «решение ↔ копия» пиннится здесь, а паритет со Python-словарём —
    // tests/contract/test_refusal_reason_parity.py.
    expect(serverReasonCopy(SESSION_ACCESS_DENIED)).not.toBeNull();
    expect(serverReasonCopy(SESSION_ACCESS_DENIED)).not.toContain(SESSION_ACCESS_DENIED);
  });
});
