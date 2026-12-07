/**
 * «Использовать» для документного инструмента (ADR-0043 S3 → A2).
 *
 * Кнопка не включает плагин: она вставляет в composer просьбу с тем глаголом, который
 * домен (`domain/content/export_request.py`) считает достаточным, чтобы отрендерить файл.
 * Тест пинует ровно эту связку: если словарь домена изменится, эти строки обязаны
 * измениться вместе с ним, иначе «Использовать» начнёт молча не срабатывать.
 */
import { describe, expect, it } from 'vitest';

import { isCarrierPlugin, pluginDraftFor } from '../../src/lib/pluginPrompt';

describe('pluginDraftFor', () => {
  it('asks for each carrier with the verb the domain matches on', () => {
    expect(pluginDraftFor('pdf', '')).toBe('Оформи ответ в PDF: ');
    expect(pluginDraftFor('word', '')).toBe('Оформи ответ в Word: ');
    expect(pluginDraftFor('excel', '')).toBe('Сделай таблицу в Excel: ');
  });

  it('keeps the user text and appends the carrier instead of replacing it', () => {
    expect(pluginDraftFor('word', 'Напиши письмо клиенту')).toBe(
      'Напиши письмо клиенту — оформи в Word'
    );
  });

  it('does not duplicate the delivery verb on an empty-but-spaced composer', () => {
    expect(pluginDraftFor('pdf', '   \n ')).toBe('Оформи ответ в PDF: ');
  });

  it('returns null for a connector: it has no carrier phrase to insert', () => {
    expect(pluginDraftFor('gmail', '')).toBeNull();
    expect(pluginDraftFor('gmail', 'Проверь почту')).toBeNull();
  });

  it('swaps the carrier instead of stacking two requests in one composer', () => {
    /* Клик «Word» после «PDF» не должен давать «в PDF … в Word»: два носителя в одном
       запросе — неопределённый файл и путаница для человека. */
    expect(pluginDraftFor('word', 'Оформи ответ в PDF: ')).toBe('Оформи ответ в Word: ');
    expect(pluginDraftFor('pdf', 'Оформи ответ в Word: отчёт за март')).toBe(
      'Оформи ответ в PDF: отчёт за март'
    );
    expect(pluginDraftFor('excel', 'Сделай отчёт — оформи в Word')).toBe(
      'Сделай отчёт — оформи в Excel'
    );
    /* Два нажатия подряд оставили и начало, и хвост — оба уходят. */
    expect(pluginDraftFor('word', 'Оформи ответ в PDF: — оформи в PDF')).toBe(
      'Оформи ответ в Word: '
    );
    expect(pluginDraftFor('excel', 'Оформи ответ в PDF: — оформи в Word')).toBe(
      'Сделай таблицу в Excel: '
    );
  });
});

describe('isCarrierPlugin', () => {
  it('recognises exactly the three document tools', () => {
    expect(['pdf', 'word', 'excel'].every(isCarrierPlugin)).toBe(true);
    expect(['gmail', 'calendar', 'drive', 'outlook', 'email'].some(isCarrierPlugin)).toBe(false);
  });
});
