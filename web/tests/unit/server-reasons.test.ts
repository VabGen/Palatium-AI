// web/tests/unit/server-reasons.test.ts

import { afterEach, describe, expect, it } from 'vitest';

import { setI18nLocale } from '../../src/i18n';
import { serverReasonCopy } from '../../src/lib/serverReasons';

describe('server reason copy (F27)', () => {
  afterEach(() => setI18nLocale('ru-RU'));

  it('translates the empty-message reason in both catalogs', () => {
    setI18nLocale('ru-RU');
    expect(serverReasonCopy('empty_turn_text')).toBe('Сообщение не может быть пустым.');
    setI18nLocale('en-US');
    expect(serverReasonCopy('empty_turn_text')).toBe('Message cannot be empty.');
  });

  it('translates the long-ask reason in both catalogs', () => {
    // 2026-12-07: a 5k paste arrived as prose and the turn died inside the graph; the
    // server now refuses it as a carrier problem and the bubble must say how to fix it.
    setI18nLocale('ru-RU');
    expect(serverReasonCopy('long_ask_needs_attachment')).toBe(
      'Текст слишком длинный для сообщения — приложите его файлом.'
    );
    setI18nLocale('en-US');
    expect(serverReasonCopy('long_ask_needs_attachment')).toBe(
      'This text is too long for a message — attach it as a file.'
    );
  });

  it('never speaks a code outside the set', () => {
    // A server reason we do not know is not ours to speak: the caller falls back to its
    // own line instead of printing the machine token at a person (F25 rule).
    expect(serverReasonCopy('some_future_reason')).toBeNull();
    expect(serverReasonCopy('')).toBeNull();
    expect(serverReasonCopy('Message cannot be empty.')).toBeNull();
  });
});

describe('memory reasons (F28)', () => {
  afterEach(() => setI18nLocale('ru-RU'));

  // The router used to answer 403/400 with its own English prose ("Memory clear
  // unavailable", "scope_id must match authenticated user", "Secret pattern detected
  // in memory_save_text"); each of these now resolves to catalog copy.
  const cases = [
    ['memory_unavailable', 'Память сейчас недоступна. Попробуйте позже.'],
    ['memory_disabled_for_session', 'В этом чате память отключена.'],
    ['memory_request_invalid', 'Запрос к памяти не выполнен'],
    [
      'memory_text_secret_detected',
      'В тексте похоже на секрет (ключ или пароль). Уберите его и повторите.',
    ],
    ['memory_scope_denied', 'Нет доступа к этой памяти. Обновите страницу и попробуйте снова.'],
  ] as const;

  it.each(cases)('resolves %s in the Russian catalog', (code, copy) => {
    setI18nLocale('ru-RU');
    expect(serverReasonCopy(code)).toBe(copy);
  });

  it('resolves every memory reason in English too', () => {
    setI18nLocale('en-US');
    for (const [code] of cases) {
      const copy = serverReasonCopy(code);
      expect(copy).not.toBeNull();
      // No raw token, no leftover Russian: the English catalog answered.
      expect(copy).not.toContain(code);
      expect(copy).toMatch(/[A-Za-z]/);
      expect(copy).not.toMatch(/[А-Яа-я]/);
    }
  });
});

describe('turn refusal reasons (F29)', () => {
  afterEach(() => setI18nLocale('ru-RU'));

  // These arrive in the assistant bubble (SSE `event: error` and the REST 4xx body).
  // Before the fix the bubble showed the exception text itself: "attachment not found:
  // 3f2a…", "Daily cost budget exceeded for 'acme-org': spent=0.4213 budget=0.2",
  // "Platform kill switch is engaged".
  const cases = [
    [
      'turn_blocked_by_kill_switch',
      'Сервис временно приостановлен администратором. Попробуйте позже.',
    ],
    [
      'turn_cost_budget_exceeded',
      'Лимит расходов на этот запрос исчерпан. Попробуйте позже или сократите запрос.',
    ],
    ['session_access_denied', 'Нет доступа к этому диалогу.'],
    ['attachment_not_found', 'Файл не найден или больше недоступен.'],
    ['attachment_not_usable', 'Файл ещё не готов к использованию в ответе.'],
    ['attachment_thread_required', 'Файл нужно приложить к диалогу, а не загружать отдельно.'],
    ['attachment_refused', 'Файл отклонён при приёме.'],
  ] as const;

  it.each(cases)('resolves %s in the Russian catalog', (code, copy) => {
    setI18nLocale('ru-RU');
    expect(serverReasonCopy(code)).toBe(copy);
  });

  it('resolves every turn reason in English too, without leaking a token', () => {
    setI18nLocale('en-US');
    for (const [code] of cases) {
      const copy = serverReasonCopy(code);
      expect(copy).not.toBeNull();
      expect(copy).not.toContain(code);
      expect(copy).not.toMatch(/[А-Яа-я]/);
      // No identifiers or figures may reappear in the copy.
      expect(copy).not.toMatch(/spent=|uuid|acme/i);
    }
  });
});
