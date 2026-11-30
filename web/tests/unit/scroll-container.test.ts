import { describe, expect, it, vi } from 'vitest';

import { scrollContainerTo } from '../../src/lib/scrollContainer';

describe('scrollContainerTo', () => {
  it('зовёт scrollTo у самого контейнера, а не у документа', () => {
    const element = document.createElement('div');
    const scrollTo = vi.fn();
    element.scrollTo = scrollTo as unknown as Element['scrollTo'];
    const documentScroll = vi.spyOn(document.documentElement, 'scrollTop', 'set');

    scrollContainerTo(element, 420);

    expect(scrollTo).toHaveBeenCalledTimes(1);
    expect(scrollTo).toHaveBeenCalledWith({ top: 420, behavior: 'smooth' });
    expect(documentScroll).not.toHaveBeenCalled();
    documentScroll.mockRestore();
  });

  it('без нативного scrollTo ставит scrollTop (jsdom и старые движки)', () => {
    const element = document.createElement('div');
    // jsdom не реализует `Element.scrollTo`: фолбэк — единственный рабочий путь.
    Object.defineProperty(element, 'scrollTo', { value: undefined, configurable: true });
    const assigned: number[] = [];
    Object.defineProperty(element, 'scrollTop', {
      configurable: true,
      get: () => assigned.at(-1) ?? 0,
      set: (value: number) => {
        assigned.push(value);
      },
    });

    scrollContainerTo(element, 300, 'instant');

    expect(assigned).toEqual([300]);
    expect(element.scrollTop).toBe(300);
  });
});
