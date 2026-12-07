import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { downloadDocument, downloadDocumentXlsx } from '../../src/api/client';
import { setAuthToken } from '../../src/runtime/auth';
import type { ContentDocument } from '../../src/types/contentDocument';

/**
 * ADR-0041: XLSX — третий формат выгрузки ответа. Клиент обязан слать запрос на
 * свой эндпоинт (а не PDF/DOCX) и брать имя файла из заголовка ответа, иначе
 * пользователь получит «Excel», который Excel не откроет.
 */
const DOCUMENT = {
  schema_version: 1,
  locale: 'ru-RU',
  title: 'Возражения',
  blocks: [{ type: 'paragraph', text: 'Ответ', icon: null }],
  actions: [],
  meta: { confidence: 0.9, requires_review: false, source_refs: [] },
} as unknown as ContentDocument;

const urlObject = URL as unknown as {
  createObjectURL: (blob: Blob) => string;
  revokeObjectURL: (url: string) => void;
};

/** Минимальный двойник Response: jsdom не умеет стримить Blob через msw-перехват. */
function fakeResponse(options: {
  status?: number;
  headers?: Record<string, string>;
  body?: string;
}): Response {
  const status = options.status ?? 200;
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(options.headers ?? {}),
    blob: async () => ({ size: 2, type: 'application/octet-stream' }),
    text: async () => options.body ?? '',
    json: async () => JSON.parse(options.body ?? '{}'),
  } as unknown as Response;
}

describe('document export client', () => {
  const fetchMock = vi.fn();
  const clickMock = vi.fn();

  beforeEach(() => {
    setAuthToken('test-token');
    fetchMock.mockReset();
    clickMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    urlObject.createObjectURL = vi.fn(() => 'blob:export');
    urlObject.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(clickMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('posts to the xlsx endpoint and keeps the server file name', async () => {
    fetchMock.mockResolvedValue(
      fakeResponse({
        headers: { 'Content-Disposition': 'attachment; filename="palatium-answer.xlsx"' },
      })
    );

    await downloadDocument(DOCUMENT, 'thread-1', 'xlsx', 'u1', 'o1', { taskId: ' task-9 ' });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url.endsWith('/documents/export/xlsx')).toBe(true);
    expect(JSON.parse(String(init.body))).toEqual({
      thread_id: 'thread-1',
      document: DOCUMENT,
      task_id: 'task-9',
    });
    expect(clickMock).toHaveBeenCalledTimes(1);
    expect(urlObject.revokeObjectURL).toHaveBeenCalledWith('blob:export');
  });

  it('falls back to an .xlsx file name when the header is missing', async () => {
    fetchMock.mockResolvedValue(fakeResponse({}));
    const anchors: HTMLAnchorElement[] = [];
    const originalCreate = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation((tag: string) => {
      const element = originalCreate(tag);
      if (tag === 'a') anchors.push(element as HTMLAnchorElement);
      return element;
    });

    await downloadDocumentXlsx(DOCUMENT, 'thread-1', 'u1', 'o1');

    expect(anchors.at(-1)?.download).toBe('palatium-answer.xlsx');
  });

  it('surfaces a failed export instead of downloading an error page', async () => {
    fetchMock.mockResolvedValue(
      fakeResponse({
        status: 503,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ detail: 'XLSX export unavailable' }),
      })
    );

    await expect(downloadDocumentXlsx(DOCUMENT, 'thread-1', 'u1', 'o1')).rejects.toBeTruthy();

    expect(clickMock).not.toHaveBeenCalled();
  });
});
