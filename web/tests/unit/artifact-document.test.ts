import { describe, expect, it } from 'vitest';

import { isArtifactWorthy } from '../../src/lib/artifactDocument';
import type { ContentDocument } from '../../src/types/contentDocument';

function doc(overrides: Partial<ContentDocument> = {}): ContentDocument {
  return {
    schema_version: 1,
    locale: 'ru-RU',
    title: '',
    blocks: [{ type: 'paragraph', text: 'Короткий ответ.' }],
    actions: [],
    meta: {
      confidence: 1,
      requires_review: false,
      source_refs: [],
      interaction: 'none',
    },
    ...overrides,
  };
}

describe('isArtifactWorthy', () => {
  it('rejects a short single paragraph (ack / format_only class)', () => {
    expect(isArtifactWorthy(doc())).toBe(false);
  });

  it('rejects an ordinary answer even when it carries a dense kv block', () => {
    // Kimi: the answer body is not an artifact. The 20.11 audit defect was exactly
    // this promotion — the side pane showed a second copy of the chat reply.
    expect(
      isArtifactWorthy(
        doc({
          blocks: [
            { type: 'paragraph', text: 'Введение' },
            { type: 'kv', items: [{ label: 'Статус', value: 'Ок' }] },
          ],
        })
      )
    ).toBe(false);
  });

  it('rejects tables, charts, code, steps and lists as answer content', () => {
    const dense: ContentDocument['blocks'] = [
      { type: 'table', columns: ['A'], rows: [['1']] },
      { type: 'chart', kind: 'bar', labels: ['A'], series: [{ name: 's', values: [1] }] },
      { type: 'code', language: 'python', content: 'print(1)' },
      { type: 'formula', latex: 'x^2' },
      { type: 'steps', items: [{ title: 'Шаг', body: 'Тело' }] },
      { type: 'list', style: 'unordered', items: [{ text: 'Пункт' }] },
    ];
    for (const block of dense) {
      expect(isArtifactWorthy(doc({ blocks: [block] })), block.type).toBe(false);
    }
  });

  it('rejects multi-section and long-answer shapes (mass alone is not an artifact)', () => {
    expect(
      isArtifactWorthy(
        doc({
          blocks: [
            { type: 'heading', level: 2, text: 'Шаг 1' },
            { type: 'paragraph', text: 'Бульон.' },
            { type: 'heading', level: 2, text: 'Шаг 2' },
            { type: 'paragraph', text: 'Зажарка.' },
          ],
        })
      )
    ).toBe(false);
    expect(isArtifactWorthy(doc({ blocks: [{ type: 'paragraph', text: 'а'.repeat(2000) }] }))).toBe(
      false
    );
  });

  it('ignores citations and HITL actions as sole artifact signals', () => {
    expect(
      isArtifactWorthy(
        doc({
          actions: [
            {
              action_id: 'a1',
              label: 'Вариант',
              kind: 'custom',
              style: 'secondary',
              requires_confirmation: false,
              risk_score: 0,
            },
          ],
          meta: {
            confidence: 1,
            requires_review: false,
            source_refs: ['Договор.pdf'],
            citations: [
              {
                source_ref: 'Договор.pdf',
                quote: 'п.1',
                anchor: 'url_only',
              },
            ],
            interaction: 'choice',
          },
        })
      )
    ).toBe(false);
  });

  it('accepts a widget block — the pointer to an external object (ADR 0006)', () => {
    expect(
      isArtifactWorthy(
        doc({
          blocks: [
            { type: 'paragraph', text: 'Собрал сводку.' },
            { type: 'widget', kind: 'dashboard', ref_id: 'dash-1', title: 'Входящие' },
          ],
        })
      )
    ).toBe(true);
  });

  it('rejects an empty document even with a widget-free shape', () => {
    expect(isArtifactWorthy(doc({ blocks: [] }))).toBe(false);
  });
});

describe('declared response shape (C2b)', () => {
  it('never promotes a declared prose answer, even with a widget block', () => {
    expect(
      isArtifactWorthy(
        doc({
          blocks: [{ type: 'widget', kind: 'dashboard', ref_id: 'dash-1' }],
        }),
        'prose'
      )
    ).toBe(false);
  });

  it('keeps the object rule for a declared structured shape', () => {
    expect(
      isArtifactWorthy(
        doc({ blocks: [{ type: 'widget', kind: 'dashboard', ref_id: 'dash-1' }] }),
        'plan'
      )
    ).toBe(true);
  });

  it('keeps the object rule when the server declared no explicit shape', () => {
    expect(
      isArtifactWorthy(
        doc({ blocks: [{ type: 'widget', kind: 'dashboard', ref_id: 'dash-1' }] }),
        'auto'
      )
    ).toBe(true);
    expect(isArtifactWorthy(doc(), null)).toBe(false);
  });
});
