import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { BlockRenderer } from '../../src/components/BlockRenderer';
import { InlineMarkdown } from '../../src/components/InlineMarkdown';
import type { ContentDocument } from '../../src/types/contentDocument';

describe('InlineMarkdown', () => {
  it('renders bold and italic without visible asterisks', () => {
    render(<InlineMarkdown text="**Добавлено:** компонент *заказным*" />);
    expect(screen.getByText('Добавлено:')).toBeInTheDocument();
    expect(screen.getByText('заказным')).toBeInTheDocument();
    expect(screen.queryByText(/\*\*/)).toBeNull();
    expect(screen.getByText('Добавлено:').tagName).toBe('STRONG');
    expect(screen.getByText('заказным').tagName).toBe('EM');
  });

  it('repairs unclosed bold from table/kv cells (live comparison leak)', () => {
    render(<InlineMarkdown text="**Скан 1" />);
    expect(screen.getByText('Скан 1').tagName).toBe('STRONG');
    expect(screen.queryByText(/\*\*/)).toBeNull();
  });

  it('repairs spaced bold openers that CommonMark would leave literal', () => {
    render(<InlineMarkdown text="** Вводит четкое правило" />);
    expect(screen.getByText('Вводит четкое правило').tagName).toBe('STRONG');
    expect(screen.queryByText(/\*\*/)).toBeNull();
  });

  it('turns resolvable [n] into cite buttons that open the source (no hash jump)', () => {
    const onCiteClick = vi.fn();
    render(
      <InlineMarkdown
        text="Вывод по договору[1]."
        sourceRefs={['Скан 1.pdf', 'Скан 2.pdf']}
        onCiteClick={onCiteClick}
      />
    );
    const chip = screen.getByRole('button', { name: '1: Скан 1.pdf' });
    expect(chip).toHaveClass('cite-marker');
    expect(chip).not.toHaveAttribute('href');
    fireEvent.click(chip);
    expect(onCiteClick).toHaveBeenCalledWith(1, 'Скан 1.pdf');
  });

  it('keeps [n] plain when outside sourceRefs range', () => {
    render(<InlineMarkdown text="Ссылка[9]." sourceRefs={['Скан 1.pdf']} />);
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByText(/Ссылка\[9\]\./)).toBeInTheDocument();
  });
});

describe('BlockRenderer table cells', () => {
  it('does not show raw markdown markers in table cells', () => {
    const doc: ContentDocument = {
      schema_version: 1,
      locale: 'ru',
      blocks: [
        {
          type: 'table',
          columns: ['Пункт', 'Суть отличия'],
          rows: [['**6.2**', '**Защита от споров.** В Скан 1 статус *заказного*.']],
        },
      ],
      actions: [],
      meta: {
        confidence: 0.9,
        requires_review: false,
        source_refs: [],
      },
    };
    render(<BlockRenderer document={doc} />);
    expect(screen.getByText('6.2')).toBeInTheDocument();
    expect(screen.getByText('Защита от споров.')).toBeInTheDocument();
    expect(screen.getByText('заказного')).toBeInTheDocument();
    expect(screen.queryByText(/\*\*6\.2\*\*/)).toBeNull();
    expect(screen.queryByText(/\*\*Защита/)).toBeNull();
  });

  it('does not show raw markers when the model forgot to close cell bold', () => {
    const doc: ContentDocument = {
      schema_version: 1,
      locale: 'ru',
      blocks: [
        {
          type: 'table',
          columns: ['Источник', 'Суть'],
          rows: [
            ['**Скан 1', '** Вводит четкое правило: бремя доказывания.'],
            ['**Скан 2', '** Отсутствует.'],
          ],
        },
      ],
      actions: [],
      meta: {
        confidence: 0.9,
        requires_review: false,
        source_refs: [],
      },
    };
    render(<BlockRenderer document={doc} />);
    expect(screen.getByText('Скан 1').tagName).toBe('STRONG');
    expect(screen.getByText('Скан 2').tagName).toBe('STRONG');
    expect(screen.getByText(/Вводит четкое правило/).tagName).toBe('STRONG');
    expect(screen.queryByText(/\*\*/)).toBeNull();
  });
});
