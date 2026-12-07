/**
 * Composer chrome for Continuity ``answer_source`` (ADR 0032).
 * Status of the chosen world — not a client-side router. Mirrors
 * ``domain/policies/answer_source_chrome.py``.
 */

export type AnswerSource =
  | 'none'
  | 'knowledge_corpus'
  | 'edms_corpus'
  | 'thread_attachments'
  | 'memory_facts'
  | 'dialog_transcript';

export type AnswerSourceChromeKind =
  'none' | 'knowledge' | 'edms' | 'attachments' | 'memory' | 'dialog' | 'clarify_source';

export type AnswerSourceChrome = {
  kind: AnswerSourceChromeKind;
  answerSource: AnswerSource;
  multiFileCompare: boolean;
  clarify: boolean;
};

const ANSWER_SOURCES = new Set<string>([
  'none',
  'knowledge_corpus',
  'edms_corpus',
  'thread_attachments',
  'memory_facts',
  'dialog_transcript',
]);

const SOURCE_TO_CHROME: Record<AnswerSource, AnswerSourceChromeKind> = {
  none: 'none',
  knowledge_corpus: 'knowledge',
  edms_corpus: 'edms',
  thread_attachments: 'attachments',
  memory_facts: 'memory',
  dialog_transcript: 'dialog',
};

export function coerceAnswerSource(raw: string | null | undefined): AnswerSource {
  const token = (raw ?? '').trim();
  if (ANSWER_SOURCES.has(token)) return token as AnswerSource;
  return 'none';
}

export function resolveAnswerSourceChrome(input: {
  answerSource?: string | null;
  clarifyAnswerSource?: boolean;
  attachmentScope?: string | null;
}): AnswerSourceChrome {
  const source = coerceAnswerSource(input.answerSource);
  const multi = (input.attachmentScope ?? '').trim() === 'all' && source === 'thread_attachments';
  if (input.clarifyAnswerSource) {
    return {
      kind: 'clarify_source',
      answerSource: source,
      multiFileCompare: false,
      clarify: true,
    };
  }
  return {
    kind: SOURCE_TO_CHROME[source],
    answerSource: source,
    multiFileCompare: multi,
    clarify: false,
  };
}

/** Primary composer status chips (Знания / СЭД / вложения). */
export type AnswerSourceStatusChipId = 'knowledge' | 'edms' | 'attachments';

export const ANSWER_SOURCE_STATUS_CHIPS: AnswerSourceStatusChipId[] = [
  'knowledge',
  'edms',
  'attachments',
];

export function isAnswerSourceStatusActive(
  chip: AnswerSourceStatusChipId,
  chrome: AnswerSourceChrome | null
): boolean {
  if (!chrome) return false;
  if (chrome.clarify) return true;
  return chrome.kind === chip;
}
