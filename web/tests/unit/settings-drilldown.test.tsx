import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SettingsPage } from '../../src/components/SettingsPage';
import { t } from '../../src/i18n';

/**
 * kimi mobile settings are list → detail. The regression this pins: narrow
 * widths rendered every section as one horizontally scrolling tab strip, so
 * picking a section meant dragging a 17px OS scrollbar.
 */
function stubViewport(narrow: boolean): void {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value(query: string): MediaQueryList {
      return {
        matches: query === '(max-width: 760px)' ? narrow : false,
        media: query,
        onchange: null,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        addListener: () => undefined,
        removeListener: () => undefined,
        dispatchEvent: () => false,
      } as unknown as MediaQueryList;
    },
  });
}

function renderPage(props: {
  index: boolean;
  section?: Parameters<typeof SettingsPage>[0]['section'];
  narrow: boolean;
}) {
  stubViewport(props.narrow);
  const onSection = vi.fn();
  const onIndex = vi.fn();
  const onBack = vi.fn();
  const view = render(
    <SettingsPage
      section={props.section ?? 'account'}
      index={props.index}
      onSection={onSection}
      onIndex={onIndex}
      onBack={onBack}
      userName="Геннадий Вабищевич"
    />
  );
  return { ...view, onSection, onIndex, onBack };
}

describe('SettingsPage narrow drill-down', () => {
  beforeEach(() => {
    window.location.hash = '';
  });

  it('renders the grouped list, not a tab strip, at index', () => {
    const { container, onSection } = renderPage({ index: true, narrow: true });

    expect(container.querySelector('.settings-layer')).toHaveClass('is-index');
    // Every section is a full-width row with a drill-down chevron.
    const rows = container.querySelectorAll('.settings-nav__item');
    expect(rows).toHaveLength(9);
    expect(container.querySelectorAll('.settings-nav__chevron')).toHaveLength(9);

    fireEvent.click(screen.getByRole('button', { name: t('settings.nav.appearance') }));
    expect(onSection).toHaveBeenCalledWith('appearance');
  });

  it('opens one section with a back control to the list', () => {
    const { container, onIndex } = renderPage({
      index: false,
      section: 'appearance',
      narrow: true,
    });

    expect(container.querySelector('.settings-layer')).toHaveClass('is-detail');
    expect(screen.getByText(t('settings.appearance.theme'))).toBeInTheDocument();
    // Sections outside the drilled-in one are not mounted.
    expect(screen.queryByText(t('settings.account.linked'))).toBeNull();

    const back = container.querySelector('.settings-panel__bar .settings-nav__back');
    expect(back).not.toBeNull();
    fireEvent.click(back as Element);
    expect(onIndex).toHaveBeenCalled();
  });

  it('keeps the split rail + panel above the drill-down breakpoint', () => {
    const { container } = renderPage({ index: false, section: 'appearance', narrow: false });

    expect(container.querySelector('.settings-layer')).toHaveClass('is-split');
    expect(container.querySelectorAll('.settings-nav__item')).toHaveLength(9);
    expect(screen.getByText(t('settings.appearance.theme'))).toBeInTheDocument();
    expect(container.querySelector('.settings-panel__bar')).not.toBeNull();
  });
});
