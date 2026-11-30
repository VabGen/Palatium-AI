import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { BlockRenderer } from '../../src/components/BlockRenderer';
import { stripResolvableCites } from '../../src/components/InlineMarkdown';
import type { ContentDocument, TableBlock } from '../../src/types/contentDocument';

function docWithTable(block: TableBlock, sourceRefs: string[] = []): ContentDocument {
  return {
    schema_version: 1,
    locale: 'ru-RU',
    title: '',
    blocks: [block],
    actions: [],
    meta: { confidence: 1, requires_review: false, source_refs: sourceRefs, interaction: 'none' },
  };
}

const wideTable: TableBlock = {
  type: 'table',
  columns: ['Критерий', 'Вариант A', 'Вариант B', 'Вариант C', 'Вариант D'],
  rows: [
    ['Цена', '10', '12', '14', '16'],
    ['Срок', '3 мес', '4 мес', '5 мес', '6 мес'],
  ],
};

const narrowTable: TableBlock = {
  type: 'table',
  columns: ['Критерий', 'Значение'],
  rows: [['Цена', '10']],
};

describe('BlockRenderer wide table → mobile cards', () => {
  it('marks a table with more than four columns as stacked', () => {
    const { container } = render(<BlockRenderer document={docWithTable(wideTable)} />);
    const wrap = container.querySelector('.block-table-wrap');
    expect(wrap?.classList.contains('block-table-wrap--stacked')).toBe(true);
  });

  it('leaves a table that fits a phone as a grid', () => {
    const { container } = render(<BlockRenderer document={docWithTable(narrowTable)} />);
    const wrap = container.querySelector('.block-table-wrap');
    expect(wrap?.classList.contains('block-table-wrap--stacked')).toBe(false);
  });

  it('carries the column name on every value so a stacked card is readable', () => {
    const { container } = render(<BlockRenderer document={docWithTable(wideTable)} />);
    const cells = [...container.querySelectorAll('td')];
    expect(cells).toHaveLength(10);
    expect(cells[0]?.getAttribute('data-label')).toBe('Критерий');
    expect(cells[1]?.getAttribute('data-label')).toBe('Вариант A');
    expect(cells[4]?.getAttribute('data-label')).toBe('Вариант D');
    // The label is inert chrome on desktop: the header row is the grid's label there.
    expect(cells[1]?.textContent).toBe('10');
  });

  it('associates the header row with its column for screen readers', () => {
    const { container } = render(<BlockRenderer document={docWithTable(wideTable)} />);
    const headers = [...container.querySelectorAll('th')];
    expect(headers).toHaveLength(5);
    expect(headers.every(th => th.getAttribute('scope') === 'col')).toBe(true);
  });

  it('keeps a cell value in one box so stacked cards do not split inline markdown', () => {
    // On a phone the cell is a flex row (label + value). A bare `<td>` as flex container
    // turns `**bold**` and a cite chip into separate flex items, which adds a gap inside
    // a sentence — the value needs its own box.
    const block: TableBlock = {
      type: 'table',
      columns: ['Цена', 'Срок', 'Риск', 'Комментарий', 'Итог'],
      rows: [['**10** дней [1]', '3 мес', 'низкий', 'нет', 'да']],
    };
    const { container } = render(<BlockRenderer document={docWithTable(block, ['Договор.pdf'])} />);
    const cell = container.querySelector('td');
    const value = cell?.querySelector('.block-table__value');
    expect(value).not.toBeNull();
    expect(cell?.children).toHaveLength(1);
    expect(value?.querySelector('strong')?.textContent).toBe('10');
    expect(value?.querySelector('.cite-marker')?.textContent).toBe('1');
  });

  it('keeps markdown and citation markers out of the card label', () => {
    const block: TableBlock = {
      type: 'table',
      columns: ['**Цена** [1]', 'Срок', 'Риск', 'Комментарий', 'Итог'],
      rows: [['10', '3 мес', 'низкий', 'нет', 'да']],
    };
    const { container } = render(<BlockRenderer document={docWithTable(block, ['Договор.pdf'])} />);
    const first = container.querySelector('td');
    expect(first?.getAttribute('data-label')).toBe('Цена');
    // The body keeps its cite chip: the label is a caption, not a replacement.
    expect(container.querySelector('.cite-marker')?.textContent).toBe('1');
  });

  it('does not leave an empty label column for an unnamed column', () => {
    const block: TableBlock = {
      type: 'table',
      columns: ['', 'A', 'B', 'C', 'D'],
      rows: [['x', '1', '2', '3', '4']],
    };
    const { container } = render(<BlockRenderer document={docWithTable(block)} />);
    expect(container.querySelector('td')?.getAttribute('data-label')).toBe('');
  });
});

describe('stripResolvableCites', () => {
  it('drops only the markers that would become chips', () => {
    expect(stripResolvableCites('Цена [1] и [9]', ['Договор.pdf'])).toBe('Цена  и [9]');
  });

  it('returns the text untouched when there are no sources', () => {
    expect(stripResolvableCites('Цена [1]', [])).toBe('Цена [1]');
  });

  it('leaves screen-reader text of an already plain cell alone', () => {
    expect(stripResolvableCites('', ['a.pdf'])).toBe('');
  });
});
