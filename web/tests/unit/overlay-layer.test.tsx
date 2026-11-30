import { fireEvent, render } from '@testing-library/react';
import { useRef, type ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { PopoverSurface } from '../../src/components/ui/PopoverSurface';
import { OverlayLayerProvider } from '../../src/lib/overlayLayer';

/**
 * Монтирует поддерево внутрь настоящего shadow root: виджет живёт именно там, и
 * панель обязана оказаться в том же дереве, иначе у неё нет стилей.
 */
function renderInShadowRoot(ui: (overlay: HTMLElement) => ReactNode) {
  const host = document.createElement('div');
  document.body.append(host);
  const shadow = host.attachShadow({ mode: 'open' });
  const overlay = document.createElement('div');
  overlay.id = 'palatium-overlay';
  const mount = document.createElement('div');
  shadow.append(mount, overlay);

  const view = render(<>{ui(overlay)}</>, { container: mount });
  return { host, shadow, overlay, view };
}

function Harness({ overlay, onDismiss }: { overlay?: HTMLElement; onDismiss: () => void }) {
  const triggerRef = useRef<HTMLDivElement>(null);
  const surface = (
    <>
      <div ref={triggerRef}>trigger</div>
      <PopoverSurface
        open
        rootRef={triggerRef}
        className="test-popover-panel"
        role="menu"
        onDismiss={onDismiss}
      >
        <span className="test-popover-row">row</span>
      </PopoverSurface>
    </>
  );
  return overlay ? (
    <OverlayLayerProvider container={overlay}>{surface}</OverlayLayerProvider>
  ) : (
    surface
  );
}

describe('слой поповеров', () => {
  it('внутри shadow root панель получает тот же shadow root, а не document.body', () => {
    const { shadow, overlay, view } = renderInShadowRoot(overlay => (
      <Harness overlay={overlay} onDismiss={vi.fn()} />
    ));

    expect(shadow.querySelector('.test-popover-panel')).not.toBeNull();
    expect(document.body.querySelector('.test-popover-panel')).toBeNull();
    expect(overlay.querySelector('.test-popover-panel')).not.toBeNull();
    view.unmount();
  });

  it('без провайдера (light-DOM приложение) панель остаётся в document.body', () => {
    const view = render(<Harness onDismiss={vi.fn()} />);

    expect(document.body.querySelector('.test-popover-panel')).not.toBeNull();
    view.unmount();
  });

  it('клик по панели не закрывает её, клик мимо — закрывает', () => {
    const onDismiss = vi.fn();
    const { overlay, view } = renderInShadowRoot(overlay => (
      <Harness overlay={overlay} onDismiss={onDismiss} />
    ));

    fireEvent.mouseDown(overlay.querySelector('.test-popover-row') as Node);
    expect(onDismiss).not.toHaveBeenCalled();

    fireEvent.mouseDown(document.body);
    expect(onDismiss).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('внутренние узлы панели не имеют стилей вне shadow root (контроль предусловия)', () => {
    // Регресс-страховка: панель в `document.body` не получает правил из `styles.css`,
    // потому что стили виджета подключены только к shadow root.
    const view = render(<Harness onDismiss={vi.fn()} />);
    const panel = document.body.querySelector('.test-popover-panel') as HTMLElement | null;

    expect(panel).not.toBeNull();
    expect(panel?.getRootNode()).toBe(document);
    view.unmount();
  });
});
