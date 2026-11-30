import { describe, expect, it } from 'vitest';

import { t } from '../../src/i18n';
import { fieldsFromFormatterResult } from '../../src/lib/hitl';
import type {
  ContentDocument,
  FormatterTaskResult,
  HITLCardView,
} from '../../src/types/contentDocument';

/**
 * `result.error` is a machine reason code (F25).
 *
 * The server fills it with codes (`formatter_output_invalid`, `attachment_text_unavailable`,
 * `revision_limit_reached`) that feed logs, `session.context.last_error` and the repeat fuse.
 * It used to be painted verbatim: `str(exc)` and English sentences became the answer body in
 * a Russian dialog, and an unknown code became a red line under a perfectly good document.
 *
 * The client owns chrome copy, so it speaks a closed set and never passes unknown text on.
 */

const DOCUMENT: ContentDocument = {
  schema_version: 1,
  locale: 'ru-RU',
  title: 'Ответ',
  blocks: [{ type: 'paragraph', text: 'Срок оплаты — 10 дней.' }],
  actions: [],
  meta: { confidence: 0.9, requires_review: false, source_refs: [] },
};

function result(overrides: Partial<FormatterTaskResult> = {}): FormatterTaskResult {
  return {
    task_id: 'task-1',
    agent_role: 'formatter',
    status: 'success',
    confidence: 0.9,
    requires_review: false,
    error: null,
    output: null,
    hitl_cards: [],
    ...overrides,
  };
}

const CARD = {
  card_id: 'card-1',
  status: 'pending',
  kind: 'choice',
  title: 'Выберите файл',
  body: '',
  options: [],
} as unknown as HITLCardView;

describe('turn error copy', () => {
  it('never paints a machine code under a delivered answer', () => {
    const fields = fieldsFromFormatterResult(
      result({ output: DOCUMENT, error: 'formatter_output_invalid' })
    );

    expect(fields.document).toBe(DOCUMENT);
    expect(fields.error).toBeUndefined();
  });

  it('never shows unknown text as the answer body', () => {
    const fields = fieldsFromFormatterResult(
      result({ status: 'failure', error: 'Quality revision limit reached (5)' })
    );

    expect(fields.error).toBe(t('msg.emptyResponse'));
    expect(fields.error).not.toContain('Quality revision');
    expect(fields.status).toBe('failure');
  });

  it('speaks a known code through the catalog', () => {
    const fields = fieldsFromFormatterResult(
      result({ status: 'failure', error: 'formatter_output_invalid' })
    );

    expect(fields.error).toBe(t('msg.formatterOutputInvalid'));
  });

  it('keeps the generic honest line when the turn carried no code', () => {
    const fields = fieldsFromFormatterResult(result({ status: 'failure' }));

    expect(fields.error).toBe(t('msg.emptyResponse'));
  });

  it('leaves the picker alone: a pending card is the outcome', () => {
    const fields = fieldsFromFormatterResult(
      result({
        status: 'partial',
        requires_review: true,
        error: 'formatter_output_invalid',
        hitl_cards: [CARD],
      })
    );

    expect(fields.hitlCards).toHaveLength(1);
    expect(fields.error).toBeUndefined();
  });
});
