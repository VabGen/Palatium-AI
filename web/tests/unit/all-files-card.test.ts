/**
 * «Все файлы» под ответом — карточка ОТВЕТА, а не треда (аудит 20.11, C3).
 *
 * Улика: `showAllFiles={threadAttachments.length > 0}` рисовал карточку на ходе,
 * который не читал ни одного файла, — просто потому что в треде когда-то были
 * вложения. Карточка описывала тред, а не ответ.
 *
 * Ключевое, что защищается тестами:
 *  - карточка появляется только если ЭТОТ ответ цитирует файл из треда;
 *  - «липкие» вложения прошлых ходов сами по себе карточку не рисуют;
 *  - если листинг треда пуст, карточка не появляется (открывать нечего);
 *  - одно и то же вложение под разными написаниями — один матч (fingerprint).
 */
import { describe, expect, it } from 'vitest';

import {
  attachmentMatchesSourceRef,
  findCitedThreadAttachment,
  resolveAnswerFiles,
  shouldShowAllFilesCard,
} from '../../src/lib/answerFiles';

const files = [
  { id: 'a1', filename: 'Договор_поставки_2026.docx' },
  { id: 'a2', filename: 'tesla_tsla_tear_sheet.pdf' },
];

describe('attachmentMatchesSourceRef', () => {
  it('collapses underscore and spaced spellings of one file', () => {
    expect(attachmentMatchesSourceRef(files[0]!, 'Договор поставки 2026.docx')).toBe(true);
    expect(attachmentMatchesSourceRef(files[0]!, '[Договор_поставки_2026.docx]')).toBe(true);
  });

  it('keeps different files apart', () => {
    expect(attachmentMatchesSourceRef(files[1]!, 'Договор_поставки_2026.docx')).toBe(false);
  });
});

describe('findCitedThreadAttachment', () => {
  it('returns the thread row the answer cites', () => {
    expect(findCitedThreadAttachment(['tesla tsla tear sheet.pdf'], files)?.id).toBe('a2');
  });

  it('returns null when the answer cites nothing', () => {
    expect(findCitedThreadAttachment([], files)).toBeNull();
  });
});

describe('shouldShowAllFilesCard', () => {
  it('shows the card when this answer cites a file the thread can list', () => {
    expect(
      shouldShowAllFilesCard({
        answerSourceNames: ['Договор поставки 2026.docx'],
        threadAttachments: files,
      })
    ).toBe(true);
  });

  it('does not show the card for sticky attachments this turn never read', () => {
    expect(
      shouldShowAllFilesCard({
        answerSourceNames: [],
        threadAttachments: files,
      })
    ).toBe(false);
  });

  it('does not show the card when the thread rail would be empty', () => {
    expect(
      shouldShowAllFilesCard({
        answerSourceNames: ['tesla_tsla_tear_sheet.pdf'],
        threadAttachments: [],
      })
    ).toBe(false);
  });

  it('does not show the card when citations name files outside the thread', () => {
    expect(
      shouldShowAllFilesCard({
        answerSourceNames: ['чужой_файл.pdf'],
        threadAttachments: files,
      })
    ).toBe(false);
  });
});

describe('resolveAnswerFiles', () => {
  it('keeps the primary pill and the all-files pill on the same fact', () => {
    const resolved = resolveAnswerFiles({
      answerSourceNames: ['tesla tsla tear sheet.pdf'],
      threadAttachments: files,
    });
    expect(resolved.primaryFile?.id).toBe('a2');
    expect(resolved.showAllFilesCard).toBe(true);
  });

  it('leaves both empty for a turn that read no files', () => {
    expect(resolveAnswerFiles({ answerSourceNames: [], threadAttachments: files })).toEqual({
      primaryFile: null,
      showAllFilesCard: false,
    });
  });
});
