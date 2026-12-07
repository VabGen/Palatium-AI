/**
 * Имя скачиваемого файла: RFC 5987 важнее ASCII-ветки.
 *
 * Улика: сервер отдаёт `filename="palatium-answer.xlsx"; filename*=UTF-8''Сравнение…`,
 * клиент читал только ASCII-ветку, и «Скачать ответ» клал на диск `palatium-answer.xlsx`,
 * хотя тот же файл в полке вложений назывался `Сравнение-тарифов.xlsx`.
 */
import { describe, expect, it } from 'vitest';

import { downloadFilename } from '../../src/lib/downloadFilename';

const CYRILLIC = `attachment; filename="palatium-answer.xlsx"; filename*=UTF-8''${encodeURIComponent(
  'Сравнение-тарифов.xlsx'
)}`;

describe('downloadFilename', () => {
  it('prefers the RFC 5987 name so a Cyrillic title survives', () => {
    expect(downloadFilename(CYRILLIC, 'fallback.xlsx')).toBe('Сравнение-тарифов.xlsx');
  });

  it('falls back to the ASCII name when the extended one is absent', () => {
    expect(downloadFilename('attachment; filename="report.pdf"', 'fallback.pdf')).toBe(
      'report.pdf'
    );
    expect(downloadFilename('attachment; filename=report.docx', 'fallback.docx')).toBe(
      'report.docx'
    );
  });

  it('keeps the caller fallback when the header is missing or useless', () => {
    expect(downloadFilename(null, 'palatium-answer.xlsx')).toBe('palatium-answer.xlsx');
    expect(downloadFilename('attachment', 'palatium-answer.pdf')).toBe('palatium-answer.pdf');
    expect(downloadFilename("attachment; filename*=UTF-8''%E0%A4%A", 'palatium-answer.pdf')).toBe(
      'palatium-answer.pdf'
    );
  });

  it('never lets the header escape the download folder', () => {
    expect(downloadFilename('attachment; filename="../../etc/passwd"', 'x.pdf')).toBe('passwd');
    expect(
      downloadFilename(
        `attachment; filename*=UTF-8''${encodeURIComponent('..\\..\\secret.xlsx')}`,
        'x'
      )
    ).toBe('secret.xlsx');
  });
});
