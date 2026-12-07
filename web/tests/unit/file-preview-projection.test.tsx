/**
 * Rail preview of a stored document (Kimi parity, Slice A).
 *
 * The server projects DOCX/XLSX/CSV/MD/TXT into the answer block union; the pane paints
 * them with the same `BlockRenderer` the chat uses. These tests pin the boundary: the
 * browser must ask for a projection *instead of* pulling the bytes, and a refused
 * projection must degrade to the download affordance, never to a blank pane.
 */
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { fetchAttachmentPreview, issueAttachmentDownload } from '../../src/api/client';
import { FilePreviewPane } from '../../src/components/FilePreviewPane';
import { t } from '../../src/i18n';
import type { AttachmentPreviewDocument } from '../../src/api/client';

vi.mock('../../src/api/client', () => ({
  fetchAttachmentPreview: vi.fn(),
  issueAttachmentDownload: vi.fn(),
}));

const previewMock = vi.mocked(fetchAttachmentPreview);
const downloadMock = vi.mocked(issueAttachmentDownload);

function renderPreview(filename: string) {
  return render(
    <FilePreviewPane
      mode="preview"
      files={[{ id: 'att-1', filename, meta: 'DOCX' }]}
      attachmentId="att-1"
      filename={filename}
      userId="u1"
      orgId="o1"
      onClose={() => undefined}
      onSelectFile={() => undefined}
      onShowList={() => undefined}
    />
  );
}

function httpError(status: number): Error & { status: number } {
  return Object.assign(new Error(`HTTP ${status}`), { status });
}

const PROJECTED: AttachmentPreviewDocument = {
  schema_version: 1,
  kind: 'document',
  title: null,
  blocks: [
    { type: 'heading', level: 2, text: 'Возражения на заявление' },
    { type: 'paragraph', text: 'Расчёт неустойки по договору подряда.' },
    {
      type: 'table',
      columns: ['Требование', 'Сумма'],
      rows: [['Основной долг', '4 600']],
    },
  ],
  notes: ['images_omitted'],
};

describe('FilePreviewPane projected documents', () => {
  it('paints server blocks with the answer renderer and never requests the bytes', async () => {
    previewMock.mockResolvedValue(PROJECTED);

    const { container } = renderPreview('vozrazheniya.docx');

    expect(await screen.findByText('Возражения на заявление')).toBeTruthy();
    expect(screen.getByText('Расчёт неустойки по договору подряда.')).toBeTruthy();
    expect(screen.getByText('4 600')).toBeTruthy();
    expect(container.querySelector('table.block-table')).not.toBeNull();
    // The projection is the whole point: no presigned GET, no blob in this process.
    expect(downloadMock).not.toHaveBeenCalled();
    expect(previewMock).toHaveBeenCalledWith('att-1', 'u1', 'o1');
  });

  it('names what the projection omitted instead of hiding it', async () => {
    previewMock.mockResolvedValue(PROJECTED);

    renderPreview('vozrazheniya.docx');

    expect(await screen.findByText(t('attach.previewNote.imagesOmitted'))).toBeTruthy();
  });

  it('disables zoom but keeps download for a reflowing projection', async () => {
    previewMock.mockResolvedValue(PROJECTED);

    renderPreview('vozrazheniya.docx');

    await screen.findByText('Возражения на заявление');
    expect(screen.getByRole('button', { name: t('attach.previewZoomIn') })).toBeDisabled();
    expect(screen.getByRole('button', { name: t('attach.previewZoomOut') })).toBeDisabled();
    expect(screen.getByRole('button', { name: t('attach.download') })).toBeEnabled();
  });

  it('asks the server to project a spreadsheet, not only a Word file', async () => {
    previewMock.mockResolvedValue({ ...PROJECTED, kind: 'sheet', notes: [] });

    renderPreview('portfolio.csv');

    await screen.findByText('Возражения на заявление');
    expect(previewMock).toHaveBeenCalledTimes(1);
    expect(downloadMock).not.toHaveBeenCalled();
  });

  it('shows an honest empty state for a file with nothing to project', async () => {
    previewMock.mockResolvedValue({
      schema_version: 1,
      kind: 'text',
      title: null,
      blocks: [],
      notes: [],
    });

    renderPreview('empty.txt');

    expect(await screen.findByText(t('attach.previewEmpty'))).toBeTruthy();
  });

  it('falls back to the download message when the type has no projector', async () => {
    previewMock.mockRejectedValue(httpError(415));
    downloadMock.mockRejectedValue(new Error('no ticket'));

    renderPreview('archive.zip');

    expect(await screen.findByText(t('attach.previewUnsupported'))).toBeTruthy();
    // The refused projection is retried once as a blob before giving up.
    expect(downloadMock).toHaveBeenCalledWith('att-1', 'u1', 'o1');
  });
});
