import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { IconArrowUp, IconPaperclip, IconPlus, IconSpark } from '../../src/icons/kimiStroke';

describe('K5 kimiStroke chrome icons', () => {
  it('draws line chrome at 1.5px stroke and currentColor', () => {
    const { container } = render(
      <>
        <IconPlus size={18} />
        <IconArrowUp size={18} />
        <IconSpark size={18} />
      </>
    );
    const svgs = container.querySelectorAll('svg');
    expect(svgs.length).toBe(3);
    for (const svg of svgs) {
      expect(svg.getAttribute('stroke-width')).toBe('1.5');
      expect(svg.getAttribute('stroke')).toBe('currentColor');
      expect(svg.getAttribute('fill')).toBe('none');
    }
  });

  it('keeps the paperclip on the kimi.ai filled glyph', () => {
    // Clip in kimi.ai — заливной iconify-глиф на сетке 1024, а не line-иконка.
    // Контракт зафиксирован отдельно: заливка currentColor, обводки нет.
    const { container } = render(<IconPaperclip size={15} />);
    const svg = container.querySelector('svg');
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute('viewBox')).toBe('0 0 1024 1024');
    expect(svg?.getAttribute('fill')).toBe('currentColor');
    expect(svg?.getAttribute('stroke-width')).toBeNull();
  });
});
