import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { FilePreviewPane } from '../../src/components/FilePreviewPane';
import { t } from '../../src/i18n';

const FILES = [{ id: 'att-1', filename: 'brief.pdf', meta: 'PDF' }] as const;

describe('FilePreviewPane index control', () => {
  it('disables the button and shows pending copy while indexing', () => {
    const onIndex = vi.fn();
    render(
      <FilePreviewPane
        mode="list"
        files={FILES}
        userId="u1"
        orgId="o1"
        onClose={() => undefined}
        onSelectFile={() => undefined}
        onShowList={() => undefined}
        onIndexToKnowledge={onIndex}
        indexingAttachmentIds={new Set(['att-1'])}
      />
    );

    const button = screen.getByRole('button', { name: t('attach.indexPending') });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(onIndex).not.toHaveBeenCalled();
  });

  it('shows a project-only hint outside a project without enabling ingest', () => {
    const onIndex = vi.fn();
    render(
      <FilePreviewPane
        mode="list"
        files={FILES}
        userId="u1"
        orgId="o1"
        onClose={() => undefined}
        onSelectFile={() => undefined}
        onShowList={() => undefined}
        indexRequiresProject
      />
    );

    const button = screen.getByRole('button', { name: t('attach.indexProjectOnly') });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(onIndex).not.toHaveBeenCalled();
  });

  it('calls onIndexToKnowledge when the project control is free', () => {
    const onIndex = vi.fn();
    render(
      <FilePreviewPane
        mode="list"
        files={FILES}
        userId="u1"
        orgId="o1"
        onClose={() => undefined}
        onSelectFile={() => undefined}
        onShowList={() => undefined}
        onIndexToKnowledge={onIndex}
      />
    );

    fireEvent.click(
      screen.getByRole('button', { name: t('attach.indexToKnowledgeNamed', { name: 'brief.pdf' }) })
    );
    expect(onIndex).toHaveBeenCalledWith('att-1', 'brief.pdf');
  });
});
