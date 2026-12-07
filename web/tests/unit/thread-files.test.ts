/**
 * Список файлов треда: сервер — истина, клиент только дополняет (ADR-0040 §5).
 *
 * Улика: панель собиралась из payload'ов сообщений, поэтому сгенерированный файл
 * (экспорт ответа) в списке не появлялся, а после перезагрузки список терял всё,
 * чего не было в сообщениях. Здесь защищается контракт слияния:
 *  - при живом серверном списке он и есть список (плюс ещё не загруженные чипы);
 *  - нечитаемый список (`null`) — это не «файлов нет», а повод взять fallback;
 *  - неготовые строки (quarantined/rejected) в панель не попадают;
 *  - дубли по id не рисуются дважды.
 */
import { describe, expect, it } from 'vitest';

import { buildThreadFileList, stagedAttachmentKey } from '../../src/lib/threadFiles';
import type { AttachmentResponse } from '../../src/api/client';

function row(overrides: Partial<AttachmentResponse> = {}): AttachmentResponse {
  return {
    attachment_id: 'a1',
    thread_id: 'thread-1',
    filename: 'Договор_поставки.docx',
    mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    size_bytes: 70 * 1024,
    mode: 'attach',
    origin: 'uploaded',
    source_task_id: null,
    status: 'ready',
    page_count: null,
    rejection_reason: null,
    error: null,
    created_at: '2026-12-07T10:00:00Z',
    expires_at: null,
    ...overrides,
  };
}

describe('buildThreadFileList', () => {
  it('uses the server list as the authority when it loaded', () => {
    const files = buildThreadFileList({
      serverItems: [
        row({ attachment_id: 'a1', filename: 'answer.pdf', mime_type: 'application/pdf' }),
      ],
      fallback: [{ id: 'stale', filename: 'old.docx', meta: 'DOCX' }],
      staged: [],
    });

    expect(files).toEqual([{ id: 'a1', filename: 'answer.pdf', meta: 'PDF 70 KB' }]);
  });

  it('lists a generated file with its own origin already recorded server-side', () => {
    const files = buildThreadFileList({
      serverItems: [
        row({
          attachment_id: 'g1',
          filename: 'Возражения.pdf',
          mime_type: 'application/pdf',
          origin: 'generated',
          source_task_id: 'fmt-1',
        }),
      ],
      fallback: [],
      staged: [],
    });

    expect(files).toHaveLength(1);
    expect(files[0]?.filename).toBe('Возражения.pdf');
  });

  it('falls back to message-derived rows when the list could not be read', () => {
    const files = buildThreadFileList({
      serverItems: null,
      fallback: [{ id: 'a1', filename: 'Договор_поставки.docx', meta: 'DOCX' }],
      staged: [],
    });

    expect(files).toEqual([{ id: 'a1', filename: 'Договор_поставки.docx', meta: 'DOCX' }]);
  });

  it('puts composer chips first and never duplicates a server row', () => {
    const files = buildThreadFileList({
      serverItems: [row({ attachment_id: 'a1' })],
      fallback: [],
      staged: [
        { id: 'a0', filename: 'new.txt', meta: 'TXT 1 KB' },
        { id: 'a1', filename: 'Договор_поставки.docx', meta: 'DOCX 70 KB' },
      ],
    });

    expect(files.map(file => file.id)).toEqual(['a0', 'a1']);
  });

  it('drops rows the user cannot open', () => {
    const files = buildThreadFileList({
      serverItems: [
        row({ attachment_id: 'q1', status: 'quarantined', rejection_reason: 'injection_detected' }),
        row({ attachment_id: 'r1', status: 'rejected', rejection_reason: 'malware_detected' }),
        row({ attachment_id: 'ok', status: 'indexed' }),
      ],
      fallback: [],
      staged: [],
    });

    expect(files.map(file => file.id)).toEqual(['ok']);
  });

  /**
   * Regression: the paperclip emptied itself right after sending.
   *
   * The list is read once per thread; a file uploaded after that read is not in the
   * snapshot, and the composer drops its ready chip on send. The shelf then had
   * neither a staged row nor a server row and reported «файлов нет» for a thread
   * whose message clearly carries the file. The shell re-reads on this key changing.
   */
  it('reports an empty key until a chip has a server row', () => {
    expect(stagedAttachmentKey([{ serverId: undefined }, {}])).toBe('');
    expect(stagedAttachmentKey([])).toBe('');
  });

  it('changes the staged key exactly when a new server row appears', () => {
    const before = stagedAttachmentKey([{ serverId: 'a1' }]);
    expect(stagedAttachmentKey([{ serverId: 'a1' }, { serverId: 'a2' }])).not.toBe(before);
    // A status flip (uploading → ready) keeps the same row: no re-read on churn.
    expect(stagedAttachmentKey([{ serverId: 'a1' }])).toBe(before);
  });

  it('keeps the staged key stable for duplicate and blank ids', () => {
    expect(stagedAttachmentKey([{ serverId: 'a1' }, { serverId: 'a1' }, { serverId: ' ' }])).toBe(
      'a1'
    );
  });
});
