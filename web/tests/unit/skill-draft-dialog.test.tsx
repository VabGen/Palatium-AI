import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { listSkills, createSkillDraft, fetchSkillReference, setSkillInstalled } = vi.hoisted(() => ({
  listSkills: vi.fn(),
  createSkillDraft: vi.fn(),
  fetchSkillReference: vi.fn(),
  setSkillInstalled: vi.fn(),
}));

vi.mock('../../src/api/client', () => ({
  listSkills,
  createSkillDraft,
  fetchSkillReference,
  setSkillInstalled,
}));

import { SkillDraftDialog } from '../../src/components/SkillDraftDialog';
import { setI18nLocale, t } from '../../src/i18n';

const LIMITS = { maxFiles: 3, maxFileBytes: 1024, extensions: ['docx', 'pdf', 'md'] };

const DRAFT = {
  name: 'equity-research',
  description: 'Reproduce the house equity-research note style.',
  category: 'documents',
  skill_md: '---\nname: equity-research\n---\n# Equity research\n',
  reference_md: '# Source documents\n\n## note.md\n\nRevenue grew 12%.\n',
  lint_ok: true,
  lint_errors: [],
  sources: [{ filename: 'note.md', chars: 18, pages: 1, truncated: false, error: null }],
  warnings: [],
};

function renderDialog(props: Partial<React.ComponentProps<typeof SkillDraftDialog>> = {}) {
  return render(
    <SkillDraftDialog
      open
      onClose={() => {}}
      maxFiles={LIMITS.maxFiles}
      maxFileBytes={LIMITS.maxFileBytes}
      extensions={LIMITS.extensions}
      {...props}
    />
  );
}

function pickFile(name: string, size = 12): File {
  return new File(['x'.repeat(size)], name, { type: 'text/markdown' });
}

describe('document → skill dialog', () => {
  beforeEach(() => {
    setI18nLocale('ru-RU');
    listSkills.mockReset();
    createSkillDraft.mockReset();
  });

  it('builds a draft from the picked documents and shows both files', async () => {
    createSkillDraft.mockResolvedValue(DRAFT);

    renderDialog();
    const input = screen.getByLabelText(t('skills.draft.dropTitle'));
    fireEvent.change(input, { target: { files: [pickFile('note.md')] } });
    fireEvent.change(screen.getByPlaceholderText(t('skills.draft.descriptionPlaceholder')), {
      target: { value: 'Match the note style' },
    });

    fireEvent.click(screen.getByRole('button', { name: t('skills.draft.build') }));

    expect(await screen.findByText('equity-research')).toBeInTheDocument();
    expect(createSkillDraft).toHaveBeenCalledWith(
      [expect.any(File)],
      'Match the note style',
      '',
      undefined,
      undefined,
      expect.any(AbortSignal)
    );

    /* The preview opens on SKILL.md; reference.md is one tab away, not merged into it. */
    expect(screen.getByRole('tab', { name: 'SKILL.md' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'reference.md' }));
    expect(await screen.findByText(/Revenue grew 12%/)).toBeInTheDocument();
  });

  it('rejects an unsupported format before any upload happens', async () => {
    renderDialog();
    const input = screen.getByLabelText(t('skills.draft.dropTitle'));

    fireEvent.change(input, { target: { files: [pickFile('payload.exe')] } });

    expect(screen.getByRole('alert')).toHaveTextContent(
      t('skills.draft.badType', { name: 'payload.exe' })
    );
    expect(createSkillDraft).not.toHaveBeenCalled();
    expect(screen.queryByText('payload.exe')).toBeNull();
  });

  it('rejects a file over the advertised size', async () => {
    renderDialog();
    const input = screen.getByLabelText(t('skills.draft.dropTitle'));

    fireEvent.change(input, { target: { files: [pickFile('big.md', 4096)] } });

    expect(screen.getByRole('alert')).toHaveTextContent('big.md');
    expect(screen.queryByText('big.md')).toBeNull();
  });

  it('caps the batch at the advertised file count', async () => {
    renderDialog({ maxFiles: 1 });
    const input = screen.getByLabelText(t('skills.draft.dropTitle'));

    fireEvent.change(input, {
      target: { files: [pickFile('a.md'), pickFile('b.md')] },
    });

    expect(screen.getByRole('alert')).toHaveTextContent(t('skills.draft.tooMany', { max: '1' }));
    expect(screen.getByText('a.md')).toBeInTheDocument();
  });

  it('keeps the dialog open and reports a failed build', async () => {
    createSkillDraft.mockRejectedValue(new Error('503'));

    renderDialog();
    const input = screen.getByLabelText(t('skills.draft.dropTitle'));
    fireEvent.change(input, { target: { files: [pickFile('note.md')] } });
    fireEvent.change(screen.getByPlaceholderText(t('skills.draft.descriptionPlaceholder')), {
      target: { value: 'Match the note style' },
    });
    fireEvent.click(screen.getByRole('button', { name: t('skills.draft.build') }));

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('503'));
    expect(screen.getByRole('button', { name: t('skills.draft.build') })).toBeInTheDocument();
  });

  it('disables building until a document and a description are present', () => {
    renderDialog();

    const build = screen.getByRole('button', { name: t('skills.draft.build') });
    expect(build).toBeDisabled();
  });

  it('shows the per-file parse failure instead of hiding the broken source', async () => {
    createSkillDraft.mockResolvedValue({
      ...DRAFT,
      sources: [
        {
          filename: 'broken.pdf',
          chars: 0,
          pages: 0,
          truncated: false,
          error: 'broken.pdf: cannot read',
        },
      ],
      warnings: ['no text extracted from broken.pdf'],
    });

    renderDialog();
    const input = screen.getByLabelText(t('skills.draft.dropTitle'));
    fireEvent.change(input, { target: { files: [pickFile('note.md')] } });
    fireEvent.change(screen.getByPlaceholderText(t('skills.draft.descriptionPlaceholder')), {
      target: { value: 'Match the note style' },
    });
    fireEvent.click(screen.getByRole('button', { name: t('skills.draft.build') }));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText(t('skills.draft.sourceFailed'))).toBeInTheDocument();
    expect(within(dialog).getByText('no text extracted from broken.pdf')).toBeInTheDocument();
  });
});
