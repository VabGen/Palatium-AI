import { describe, expect, it } from 'vitest';
import { render, fireEvent } from '@testing-library/react';
import { KimiAnimatedGlyph } from '../../src/icons/KimiAnimatedGlyph';

describe('KimiAnimatedGlyph', () => {
  it('scopes ids so two instances do not collide', () => {
    const { container } = render(
      <>
        <KimiAnimatedGlyph name="newChat" size={18} />
        <KimiAnimatedGlyph name="newChat" size={18} />
      </>
    );
    const ids = [...container.querySelectorAll('[id]')].map(el => el.id);
    expect(ids.length).toBeGreaterThan(0);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('flips data-animation-phase on host pointer enter/leave', () => {
    const { container } = render(
      <button type="button">
        <KimiAnimatedGlyph name="plugins" size={18} />
        Plugins
      </button>
    );
    const wrap = container.querySelector('[data-animation-icon-wrapper]')!;
    const host = container.querySelector('button')!;
    expect(wrap.getAttribute('data-animation-phase')).toBe('idle');
    fireEvent.pointerEnter(host);
    expect(wrap.getAttribute('data-animation-phase')).toBe('enter');
    fireEvent.pointerLeave(host);
    expect(wrap.getAttribute('data-animation-phase')).toBe('idle');
  });

  it('swaps idle/enter layers for timeline icons', () => {
    const { container } = render(
      <button type="button">
        <KimiAnimatedGlyph name="docs" size={18} />
      </button>
    );
    const wrap = container.querySelector('[data-animation-icon-wrapper]')!;
    const host = container.querySelector('button')!;
    const idle = () => wrap.querySelector('[data-animation-icon-layer="idle"]');
    const enter = () => wrap.querySelector('[data-animation-icon-layer="enter"]');

    expect(idle()?.hasAttribute('hidden')).toBe(false);
    expect(enter()?.hasAttribute('hidden')).toBe(true);

    fireEvent.pointerEnter(host);
    expect(idle()?.hasAttribute('hidden')).toBe(true);
    expect(enter()?.hasAttribute('hidden')).toBe(false);
  });
});
