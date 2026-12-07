import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Toaster } from 'react-hot-toast';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { listSkills, fetchSkillReference, setSkillInstalled, fetchSkillFile, updateUserSkill } =
  vi.hoisted(() => ({
    listSkills: vi.fn(),
    fetchSkillReference: vi.fn(),
    setSkillInstalled: vi.fn(),
    fetchSkillFile: vi.fn(),
    updateUserSkill: vi.fn(),
  }));

vi.mock('../../src/api/client', () => ({
  listSkills,
  fetchSkillReference,
  setSkillInstalled,
  fetchSkillFile,
  updateUserSkill,
}));

import { SkillsPage } from '../../src/components/SkillsPage';
import { setI18nLocale, t } from '../../src/i18n';

const CATALOG = {
  items: [
    {
      name: 'meeting-minutes',
      description: 'Minutes are the record of decisions.',
      version: '1.0.1',
      has_reference: false,
      category: 'planning',
      shapes: [],
      installed: true,
    },
    {
      name: 'report-writing',
      description: 'Reports that a busy reader can act on.',
      version: '1.0.1',
      has_reference: true,
      category: 'documents',
      shapes: [],
      installed: false,
    },
  ],
  count: 2,
  categories: ['documents', 'analysis', 'planning', 'engineering', 'marketing', 'localization'],
};

function renderPage(onUseSkill?: (name: string) => void) {
  return render(
    <>
      <SkillsPage activeTab="skills" onTabChange={() => {}} onUseSkill={onUseSkill} />
      {/* The added-toast carries the "Попробовать" action, so it needs a real Toaster. */}
      <Toaster />
    </>
  );
}

describe('skills catalog page', () => {
  beforeEach(() => {
    setI18nLocale('ru-RU');
    listSkills.mockReset();
    fetchSkillReference.mockReset();
    setSkillInstalled.mockReset();
    fetchSkillFile.mockReset();
    updateUserSkill.mockReset();
  });

  it('renders the real catalog grouped by the areas the skills declare', async () => {
    listSkills.mockResolvedValue(CATALOG);

    renderPage();

    expect(await screen.findByText('meeting-minutes')).toBeInTheDocument();
    expect(screen.getByText('report-writing')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: t('skills.cat.documents') })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: t('skills.cat.planning') })).toBeInTheDocument();
    // Areas with no skills in the catalog must not produce an empty section.
    expect(screen.queryByRole('heading', { name: t('skills.cat.marketing') })).toBeNull();
  });

  it('filters cards by the search query', async () => {
    listSkills.mockResolvedValue(CATALOG);

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(screen.getByRole('button', { name: t('skills.search') }));
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'meeting' } });

    await waitFor(() => expect(screen.queryByText('report-writing')).toBeNull());
    expect(screen.getByText('meeting-minutes')).toBeInTheDocument();
  });

  it('opens the level-3 body of a skill in a dialog', async () => {
    listSkills.mockResolvedValue(CATALOG);
    fetchSkillReference.mockResolvedValue({
      name: 'meeting-minutes',
      kind: 'skill_body',
      content: '# Meeting minutes\n\nDecisions, actions, open questions.',
      truncated: false,
      path: 'SKILL.md',
      files: [],
    });

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(
      screen.getByRole('button', { name: t('skills.useNamed', { name: 'meeting-minutes' }) })
    );

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('meeting-minutes')).toBeInTheDocument();
    expect(
      await within(dialog).findByText(/Decisions, actions, open questions\./)
    ).toBeInTheDocument();
    expect(fetchSkillReference).toHaveBeenCalledWith(
      'meeting-minutes',
      expect.any(String),
      expect.any(String),
      expect.any(AbortSignal)
    );
  });

  it('opens the level-3 body from the card title (Kimi: the whole card is the door)', async () => {
    listSkills.mockResolvedValue(CATALOG);
    fetchSkillReference.mockResolvedValue({
      name: 'meeting-minutes',
      kind: 'skill_body',
      content: '# Meeting minutes\n\nDecisions, actions, open questions.',
      truncated: false,
      path: 'SKILL.md',
      files: [],
    });

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(
      screen.getByRole('button', {
        name: t('skills.openNamed', { name: 'meeting-minutes' }),
      })
    );

    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('attaches an installed skill to the composer instead of opening it', async () => {
    listSkills.mockResolvedValue(CATALOG);
    const onUseSkill = vi.fn();

    renderPage(onUseSkill);
    await screen.findByText('meeting-minutes');

    fireEvent.click(
      screen.getByRole('button', { name: t('skills.useNamed', { name: 'meeting-minutes' }) })
    );

    /* «Использовать» is a turn action: the shell pins it and switches to the chat, so
       the catalog must not also open the read-only dialog. */
    expect(onUseSkill).toHaveBeenCalledWith('meeting-minutes');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('pins from inside the detail dialog with «Попробовать»', async () => {
    listSkills.mockResolvedValue(CATALOG);
    fetchSkillReference.mockResolvedValue({
      name: 'meeting-minutes',
      kind: 'skill_body',
      content: '# Meeting minutes\n\nDecisions, actions, open questions.',
      truncated: false,
      path: 'SKILL.md',
      files: [],
    });
    const onUseSkill = vi.fn();

    renderPage(onUseSkill);
    await screen.findByText('meeting-minutes');

    fireEvent.click(
      screen.getByRole('button', {
        name: t('skills.openNamed', { name: 'meeting-minutes' }),
      })
    );
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: t('skills.tryIt') }));

    expect(onUseSkill).toHaveBeenCalledWith('meeting-minutes');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('adds a removed skill from its card and patches the card from the server answer', async () => {
    listSkills.mockResolvedValue(CATALOG);
    setSkillInstalled.mockResolvedValue({ name: 'report-writing', installed: true });

    renderPage();
    await screen.findByText('report-writing');

    fireEvent.click(screen.getByRole('button', { name: t('skills.add') }));

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: t('skills.useNamed', { name: 'report-writing' }) })
      ).toBeInTheDocument()
    );
    expect(setSkillInstalled).toHaveBeenCalledWith(
      'report-writing',
      true,
      expect.any(String),
      expect.any(String)
    );
  });

  it('offers "Попробовать" on the added toast and hands the skill to the composer', async () => {
    listSkills.mockResolvedValue(CATALOG);
    setSkillInstalled.mockResolvedValue({ name: 'report-writing', installed: true });
    const onUseSkill = vi.fn();

    renderPage(onUseSkill);
    await screen.findByText('report-writing');

    fireEvent.click(screen.getByRole('button', { name: t('skills.add') }));

    fireEvent.click(await screen.findByRole('button', { name: t('skills.tryIt') }));

    /* The page cannot pin anything itself: the shell owns the turn's chips. */
    expect(onUseSkill).toHaveBeenCalledWith('report-writing');
  });

  it('keeps the plain confirmation when there is no composer to attach the skill to', async () => {
    listSkills.mockResolvedValue(CATALOG);
    setSkillInstalled.mockResolvedValue({ name: 'report-writing', installed: true });

    renderPage();
    await screen.findByText('report-writing');

    fireEvent.click(screen.getByRole('button', { name: t('skills.add') }));

    expect(
      await screen.findByText(t('skills.addedToast', { name: 'report-writing' }))
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: t('skills.tryIt') })).not.toBeInTheDocument();
  });

  it('keeps the card in "Добавить" when the server rejects the change', async () => {
    listSkills.mockResolvedValue(CATALOG);
    setSkillInstalled.mockRejectedValue(new Error('503'));

    renderPage();
    await screen.findByText('report-writing');

    fireEvent.click(screen.getByRole('button', { name: t('skills.add') }));

    await waitFor(() => expect(setSkillInstalled).toHaveBeenCalledTimes(1));
    /* The click must not flip a card the agent cannot honour. */
    expect(screen.getByRole('button', { name: t('skills.add') })).toBeInTheDocument();
  });

  it('removes an added skill through the card menu', async () => {
    listSkills.mockResolvedValue(CATALOG);
    setSkillInstalled.mockResolvedValue({ name: 'meeting-minutes', installed: false });

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(screen.getByRole('button', { name: t('skills.actions') }));
    fireEvent.click(screen.getByRole('menuitem', { name: t('skills.remove') }));

    await waitFor(() =>
      expect(setSkillInstalled).toHaveBeenCalledWith(
        'meeting-minutes',
        false,
        expect.any(String),
        expect.any(String)
      )
    );
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: t('skills.useNamed', { name: 'meeting-minutes' }) })
      ).toBeNull()
    );
  });

  it('pins the card menu to the page layer so scrolling cannot carry it away', async () => {
    listSkills.mockResolvedValue(CATALOG);

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(screen.getByRole('button', { name: t('skills.actions') }));
    const menu = screen.getByRole('menu');

    /* A menu in flow is clipped by the scroll container and scrolls with the card.
       The shared surface portals it out and pins it to the viewport, then re-places it
       on every scroll (`useAnchoredPanel`). */
    expect(menu.parentElement).toBe(document.body);
    expect(menu).toHaveStyle({ position: 'fixed' });

    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('keeps the card menu open when the press retargets to the shadow host', async () => {
    listSkills.mockResolvedValue(CATALOG);

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(screen.getByRole('button', { name: t('skills.actions') }));
    const item = screen.getByRole('menuitem', { name: t('skills.remove') });

    /* Inside the widget's shadow root the browser retargets `mousedown` to the host,
       so `event.target` is the host while `composedPath()` still carries the panel and
       its item. A `target.closest()` check read that as "outside" and unmounted the menu
       before its click fired — every item looked dead except a lucky download. */
    const press = new Event('mousedown', { bubbles: true });
    Object.defineProperty(press, 'composedPath', {
      value: () => [item, item.parentElement as Element, document.body],
    });
    document.body.dispatchEvent(press);

    expect(screen.getByRole('menuitem', { name: t('skills.remove') })).toBeInTheDocument();
  });

  it('filters the sections down to the skills this user added', async () => {
    listSkills.mockResolvedValue(CATALOG);

    renderPage();
    await screen.findByText('meeting-minutes');

    fireEvent.click(screen.getByRole('tab', { name: t('skills.added') }));

    expect(screen.getByText('meeting-minutes')).toBeInTheDocument();
    expect(screen.queryByText('report-writing')).toBeNull();
  });

  it('shows the failure and retries the list on demand', async () => {
    listSkills.mockRejectedValueOnce(new Error('boom')).mockResolvedValueOnce(CATALOG);

    renderPage();

    expect(await screen.findByText('boom')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: t('skills.retry') }));

    expect(await screen.findByText('meeting-minutes')).toBeInTheDocument();
    expect(listSkills).toHaveBeenCalledTimes(2);
  });

  it('shows the file verbatim, frontmatter included (kimi shows the file, not an article)', async () => {
    listSkills.mockResolvedValue(CATALOG);
    const raw = '---\nname: meeting-minutes\nversion: 1.0.1\n---\n\n# Minutes\n';
    fetchSkillReference.mockResolvedValue({
      name: 'meeting-minutes',
      kind: 'skill_body',
      content: raw,
      truncated: false,
      path: 'SKILL.md',
      files: [],
    });

    renderPage();
    await screen.findByText('meeting-minutes');
    fireEvent.click(
      screen.getByRole('button', {
        name: t('skills.openNamed', { name: 'meeting-minutes' }),
      })
    );

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText(/name: meeting-minutes/)).toBeInTheDocument();
  });

  it('offers no pencil for a shipped skill: the product catalog is read-only', async () => {
    listSkills.mockResolvedValue(CATALOG);
    fetchSkillReference.mockResolvedValue({
      name: 'meeting-minutes',
      kind: 'skill_body',
      content: '# Minutes\n',
      truncated: false,
      path: 'SKILL.md',
      files: [],
    });

    renderPage();
    await screen.findByText('meeting-minutes');
    fireEvent.click(
      screen.getByRole('button', {
        name: t('skills.openNamed', { name: 'meeting-minutes' }),
      })
    );

    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).queryByRole('button', {
        name: t('skills.editNamed', { name: 'meeting-minutes' }),
      })
    ).toBeNull();
  });

  it('edits a personal skill from the dialog pencil and saves the body', async () => {
    const own = {
      ...CATALOG,
      items: [
        {
          name: 'my-report',
          description: 'My own style',
          version: '0.1.0',
          has_reference: false,
          category: 'documents',
          shapes: [],
          installed: true,
          origin: 'user' as const,
        },
      ],
      count: 1,
    };
    listSkills.mockResolvedValue(own);
    fetchSkillReference.mockResolvedValue({
      name: 'my-report',
      kind: 'skill_body',
      content: '---\nname: my-report\n---\n\n# Draft\n',
      truncated: false,
      path: 'SKILL.md',
      files: [],
    });
    fetchSkillFile.mockResolvedValue({
      path: 'SKILL.md',
      content: '---\nname: my-report\n---\n\n# Draft\n',
      truncated: false,
    });
    updateUserSkill.mockResolvedValue({
      name: 'my-report',
      description: 'My own style',
      version: '0.1.0',
      has_reference: false,
      category: 'documents',
      shapes: [],
      installed: true,
      origin: 'user',
    });

    renderPage();
    await screen.findByText('my-report');
    fireEvent.click(
      screen.getByRole('button', { name: t('skills.openNamed', { name: 'my-report' }) })
    );

    const detail = await screen.findByRole('dialog');
    fireEvent.click(
      within(detail).getByRole('button', {
        name: t('skills.editNamed', { name: 'my-report' }),
      })
    );

    const editor = await screen.findByRole('dialog');
    const area = await within(editor).findByRole('textbox', { name: 'SKILL.md' });
    fireEvent.change(area, {
      target: { value: '---\nname: my-report\n---\n\n# Draft, edited\n' },
    });
    fireEvent.click(within(editor).getByRole('button', { name: t('skills.editSave') }));

    await waitFor(() =>
      expect(updateUserSkill).toHaveBeenCalledWith(
        'my-report',
        '---\nname: my-report\n---\n\n# Draft, edited\n',
        undefined,
        expect.any(String),
        expect.any(String)
      )
    );
    await waitFor(() => expect(updateUserSkill).toHaveBeenCalledTimes(1));
  });
});
