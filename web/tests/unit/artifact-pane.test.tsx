import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ArtifactPane } from '../../src/components/ArtifactPane';
import { t } from '../../src/i18n';
import type { ContentDocument } from '../../src/types/contentDocument';

const document: ContentDocument = {
  schema_version: 1,
  locale: 'ru-RU',
  title: 'Входящие за неделю',
  blocks: [
    { type: 'paragraph', text: 'Согласовать входящее и подготовить ответ.' },
    { type: 'widget', kind: 'dashboard', ref_id: 'dash-42', title: 'Дашборд входящих' },
  ],
  actions: [],
  meta: {
    confidence: 0.9,
    requires_review: false,
    source_refs: [],
    interaction: 'none',
  },
};

describe('ArtifactPane', () => {
  it('renders the widget object (not a copy of the answer) and focuses the close control', () => {
    const onClose = vi.fn();
    render(<ArtifactPane document={document} messageId="msg-1" onClose={onClose} />);

    expect(screen.getByRole('complementary', { name: t('artifact.paneLabel') })).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Входящие за неделю' })).toBeTruthy();
    // Pane shows the object; the answer prose stays in the transcript.
    expect(screen.getByText('Дашборд входящих')).toBeTruthy();
    expect(screen.queryByText('Согласовать входящее и подготовить ответ.')).toBeNull();

    const close = screen.getByRole('button', { name: t('artifact.close') });
    expect(close).toHaveFocus();
    fireEvent.click(close);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('paints the object surface, not the pointer chip from the answer', () => {
    const { container } = render(
      <ArtifactPane document={document} messageId="msg-1" onClose={vi.fn()} />
    );

    expect(container.querySelector('.artifact-pane .widget-embed--pane')).toBeTruthy();
    // `ref_id` is the pointer's address; the pane is the object itself.
    expect(container.querySelector('.artifact-pane .widget-ref')).toBeNull();
  });

  it('names the document once — the pane header owns the title', () => {
    render(<ArtifactPane document={document} messageId="msg-1" onClose={vi.fn()} />);

    expect(screen.getAllByRole('heading', { name: 'Входящие за неделю' })).toHaveLength(1);
  });

  it('offers no answer actions — copy/export/feedback act on text this pane never shows', () => {
    const { container } = render(
      <ArtifactPane document={document} messageId="msg-1" onClose={vi.fn()} />
    );

    expect(container.querySelector('.msg-actions')).toBeNull();
    expect(screen.queryByRole('button', { name: t('action.copy') })).toBeNull();
    expect(screen.queryByRole('button', { name: t('action.exportPdf') })).toBeNull();
  });
});
