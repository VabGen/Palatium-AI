import { act, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it, vi } from 'vitest';
import { ThinkingIndicator } from '../../src/components/ThinkingIndicator';
import { MessageRow } from '../../src/components/MessageList';
import { t } from '../../src/i18n';
import { resolveAppTheme, themeScope, useAppTheme } from '../../src/lib/theme';

function ThemeProbe() {
  const anchorRef = useRef<HTMLSpanElement>(null);
  const theme = useAppTheme(anchorRef);
  return <span ref={anchorRef} data-testid="probe" data-theme-name={theme} />;
}

describe('theme scope', () => {
  it('defaults to light; dark only via data-theme=dark', () => {
    const scope = document.createElement('div');
    expect(resolveAppTheme(scope)).toBe('light');
    scope.setAttribute('data-theme', 'light');
    expect(resolveAppTheme(scope)).toBe('light');
    scope.setAttribute('data-theme', 'dark');
    expect(resolveAppTheme(scope)).toBe('dark');
  });

  it('resolves the shadow host through the boundary', () => {
    const host = document.createElement('div');
    const shadow = host.attachShadow({ mode: 'open' });
    const inner = document.createElement('span');
    shadow.append(inner);

    expect(themeScope(inner)).toBe(host);
    expect(themeScope(document.body)).toBe(document.documentElement);
  });

  it('reacts to a host attribute switch inside shadow DOM', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    const shadow = host.attachShadow({ mode: 'open' });
    const mount = document.createElement('div');
    shadow.append(mount);
    const root = createRoot(mount);

    await act(async () => root.render(<ThemeProbe />));
    expect(shadow.querySelector('[data-testid="probe"]')).toHaveAttribute(
      'data-theme-name',
      'light'
    );

    // Тёмная тема — явный opt-in на shadow host'е.
    await act(async () => {
      host.setAttribute('data-theme', 'dark');
    });
    expect(shadow.querySelector('[data-testid="probe"]')).toHaveAttribute(
      'data-theme-name',
      'dark'
    );

    await act(async () => root.unmount());
    host.remove();
  });
});

describe('ThinkingIndicator', () => {
  it('announces the phase through the live region, not the orb', () => {
    render(<ThinkingIndicator phase={{ state: 'searching', label: 'msg.pending.searching' }} />);

    const orb = document.querySelector('canvas');
    expect(orb).not.toBeNull();
    // Орб без англоязычного `aria-label`: русскую фазу даёт соседний live-region.
    expect(orb).toHaveAttribute('aria-hidden', 'true');

    const status = screen.getByRole('status');
    expect(status).toHaveClass('thinking-indicator__label');
    expect(status).toHaveTextContent(t('msg.pending.searching'));
  });

  it('shows the phase caption next to the orb', () => {
    render(<ThinkingIndicator phase={{ state: 'composing', label: 'msg.pending.composing' }} />);

    expect(document.querySelector('.thinking-indicator__label')).toHaveTextContent(
      t('msg.pending.composing')
    );
  });

  it('marks waiting rows without the dead fade-in class', () => {
    const { container } = render(
      <MessageRow role="assistant" waiting>
        <ThinkingIndicator phase={{ state: 'working', label: 'msg.pending.thinking' }} />
      </MessageRow>
    );
    expect(container.querySelector('.msg.is-waiting')).not.toBeNull();
    expect(container.querySelector('.fade-in')).toBeNull();
    expect(container.querySelector('.thinking-indicator')).not.toBeNull();
  });

  it('shows the lead caption instead of the generic phase caption', () => {
    // A5: сервер уже знает, что понял; подпись «ищу» здесь менее информативна.
    render(
      <ThinkingIndicator
        phase={{ state: 'searching', label: 'msg.pending.searching' }}
        lead="Прочитаю вложение и соберу выводы"
      />
    );

    const status = screen.getByRole('status');
    expect(status).toHaveTextContent('Прочитаю вложение и соберу выводы');
    expect(status).not.toHaveTextContent(t('msg.pending.searching'));
    // Орб по-прежнему следует за hop: меняется подпись, а не прогресс.
    expect(document.querySelector('canvas')).not.toBeNull();
  });

  it('falls back to the phase caption when the lead is blank', () => {
    render(
      <ThinkingIndicator
        phase={{ state: 'composing', label: 'msg.pending.composing' }}
        lead="   "
      />
    );

    expect(screen.getByRole('status')).toHaveTextContent(t('msg.pending.composing'));
  });

  it('crossfades a mode change through a dying layer, then drops it', () => {
    // Смена режима = новый слой поверх старого: у пресетов разная раскладка
    // точек, поэтому подменять кадр в том же canvas'е нельзя — точки телепортируются.
    vi.useFakeTimers();
    try {
      const { rerender } = render(
        <ThinkingIndicator phase={{ state: 'solving', label: 'msg.pending.solving' }} />
      );
      const layers = () => document.querySelectorAll('.thinking-indicator__orb-layer');
      expect(layers()).toHaveLength(1);
      expect(layers()[0]).toHaveClass('thinking-indicator__orb-layer--active');

      rerender(
        <ThinkingIndicator phase={{ state: 'composing', label: 'msg.pending.composing' }} />
      );
      expect(layers()).toHaveLength(2);
      expect(layers()[0]).not.toHaveClass('thinking-indicator__orb-layer--active');
      expect(layers()[1]).toHaveClass('thinking-indicator__orb-layer--active');

      // Уходящий слой живёт ровно длительность фейда из токена.
      act(() => {
        vi.advanceTimersByTime(150);
      });
      expect(layers()).toHaveLength(1);
      expect(layers()[0]).toHaveClass('thinking-indicator__orb-layer--active');
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not stack a second layer when the mode is unchanged', () => {
    const { rerender } = render(
      <ThinkingIndicator phase={{ state: 'weaving', label: 'msg.pending.planning' }} />
    );
    rerender(<ThinkingIndicator phase={{ state: 'weaving', label: 'msg.pending.planning' }} />);

    expect(document.querySelectorAll('.thinking-indicator__orb-layer')).toHaveLength(1);
  });
});
