/**
 * Stage 4 of the Skills surface: the composer's per-turn skill pins.
 *
 * Two behaviours are the contract, and neither is cosmetic:
 *  - a pin is visible above the textarea until it is dismissed, because the user must be
 *    able to see (and undo) what shapes the next answer;
 *  - the `+` menu lists the same catalog the agent routes over, so a chip can never name a
 *    skill the turn cannot load.
 */

import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { Composer } from '../../src/components/Composer';
import type { ComposerProps } from '../../src/components/Composer';
import { setI18nLocale, t } from '../../src/i18n';

const SKILLS = [
  { name: 'quarterly-report', description: 'Investor report style', category: 'documents' },
  { name: 'meeting-minutes', description: 'Minutes of decisions', category: 'planning' },
];

function renderComposer(props: Partial<ComposerProps> = {}) {
  const base: ComposerProps = {
    input: '',
    onInputChange: () => {},
    onSubmit: () => {},
    busy: false,
    canSend: false,
    overLimit: false,
    inputLength: 0,
    nearLimit: false,
    counterClass: 'composer-counter',
    counterLive: 'polite',
    hasMessages: false,
    dragActive: false,
    onDragOver: () => {},
    onDragLeave: () => {},
    onDrop: () => {},
    onPaste: () => {},
    fileInputRef: { current: null },
    composerInputRef: { current: null },
    attachmentAccept: '.pdf',
    onFilesSelected: () => {},
    projectId: '',
    projects: [],
    onProjectChange: () => {},
    intensity: 'standard',
    contextLength: 'standard',
    onIntensityChange: () => {},
    onContextLengthChange: () => {},
    onOpenPluginsPage: () => {},
    onSlashAction: () => {},
    skillOptions: SKILLS,
    ...props,
  };
  return render(<Composer {...base} />);
}

describe('composer skill pins', () => {
  beforeEach(() => {
    setI18nLocale('ru-RU');
  });

  it('shows one dismissible chip per pinned skill', () => {
    const onRemoveSkill = vi.fn();
    renderComposer({
      attachedSkills: [
        { name: 'quarterly-report', label: 'quarterly-report', category: 'documents' },
      ],
      onRemoveSkill,
    });

    const list = screen.getByRole('list', { name: t('composer.attachedSkills') });
    expect(within(list).getByText('quarterly-report')).toBeTruthy();

    fireEvent.click(
      within(list).getByRole('button', {
        name: t('composer.removeSkill', { name: 'quarterly-report' }),
      })
    );
    expect(onRemoveSkill).toHaveBeenCalledWith('quarterly-report');
  });

  it('renders no list at all when nothing is pinned', () => {
    renderComposer();
    expect(screen.queryByRole('list', { name: t('composer.attachedSkills') })).toBeNull();
  });

  it('opens the skill list from the `+` menu and toggles a pin without closing it', () => {
    const onToggleSkill = vi.fn();
    renderComposer({ onToggleSkill });

    fireEvent.click(screen.getByRole('button', { name: t('composer.tools') }));
    fireEvent.click(screen.getByRole('option', { name: new RegExp(t('slash.skills')) }));

    const option = screen.getByRole('option', { name: 'quarterly-report' });
    fireEvent.click(option);

    expect(onToggleSkill).toHaveBeenCalledWith('quarterly-report');
    // The panel stays open: attaching several skills is one visit, not three.
    expect(screen.getByRole('option', { name: 'meeting-minutes' })).toBeTruthy();
    expect(screen.getByRole('option', { name: t('slash.skillsAll') })).toBeTruthy();
  });

  it('marks an already pinned skill as selected', () => {
    renderComposer({
      attachedSkills: [{ name: 'meeting-minutes', label: 'meeting-minutes' }],
      onToggleSkill: () => {},
    });

    fireEvent.click(screen.getByRole('button', { name: t('composer.tools') }));
    fireEvent.click(screen.getByRole('option', { name: new RegExp(t('slash.skills')) }));

    const option = screen.getByRole('option', {
      name: `meeting-minutes — ${t('slash.skillsPinned')}`,
    });
    expect(option.getAttribute('aria-selected')).toBe('true');
  });

  it('offers the skills page when the catalog is empty', () => {
    renderComposer({ skillOptions: [] });

    fireEvent.click(screen.getByRole('button', { name: t('composer.tools') }));
    fireEvent.click(screen.getByRole('option', { name: new RegExp(t('slash.skills')) }));

    expect(screen.getByText(t('slash.skillsEmpty'))).toBeTruthy();
    expect(screen.getByRole('option', { name: t('slash.skillsAll') })).toBeTruthy();
  });
});
