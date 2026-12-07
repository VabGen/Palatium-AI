/**
 * Гейт пользовательской лексики: в интерфейсе нет наших технических имён.
 *
 * Симптом, из-за которого появился тест: карточка файла показала
 * «Нужен контекст СЭД: host должен передать sedToken (localStorage.token)».
 * Причина — сообщение писал разработчик для разработчика, а читал пользователь.
 * Поэтому проверяются оба конца: каталог строк и рантайм-гейт `userFacingText`.
 */
import { describe, expect, it } from 'vitest';

import { en, ru } from '../../src/i18n/messages';
import {
  leaksInternalDetail,
  userFacingErrorText,
  userFacingText,
} from '../../src/lib/userFacingError';

describe('user-facing copy', () => {
  it.each([
    ['ru', ru],
    ['en', en],
  ])('%s catalog never speaks in internal identifiers', (_locale, dictionary) => {
    const leaks = Object.entries(dictionary)
      .filter(([, value]) => leaksInternalDetail(value))
      .map(([key, value]) => `${key}: ${value}`);

    expect(leaks).toEqual([]);
  });
});

describe('userFacingText', () => {
  it.each([
    'Нужен контекст СЭД: host должен передать sedToken (localStorage.token).',
    'SED host context required: host must pass sedToken (localStorage.token).',
    'setContext() requires a valid SedContext',
    'tenant in token, user.orgId and scope.tenantId do not match',
    'Token refresh timed out (sed:auth-token-refreshed, 5000 ms)',
    'Traceback (most recent call last): File "/app/main.py", line 12',
    'attachment 3f2a is not usable (state=quarantined)',
  ])('replaces the internal detail %j with catalog copy', detail => {
    expect(leaksInternalDetail(detail)).toBe(true);
    expect(userFacingText(detail, 'Запрос не выполнен')).toBe('Запрос не выполнен');
  });

  it('keeps a sentence the server wrote for people', () => {
    const copy = 'Файл больше не доступен в этом диалоге.';
    expect(userFacingText(copy, 'Запрос не выполнен')).toBe(copy);
  });

  it('does not mistake a user file name for a module path', () => {
    const copy = 'Файл report.py отклонён при приёме.';
    expect(userFacingText(copy, 'Запрос не выполнен')).toBe(copy);
  });

  it('falls back on blank text', () => {
    expect(userFacingText('   ', 'Запрос не выполнен')).toBe('Запрос не выполнен');
  });

  it('never returns an Error message that names internals', () => {
    const err = new Error('host must pass sedToken (localStorage.token)');
    expect(userFacingErrorText(err, 'Запрос не выполнен')).toBe('Запрос не выполнен');
  });

  it('keeps a user-level Error message as is', () => {
    const err = new Error('Файл отклонён при приёме.');
    expect(userFacingErrorText(err, 'Запрос не выполнен')).toBe('Файл отклонён при приёме.');
  });
});
