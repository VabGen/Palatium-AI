/**
 * Which thread attachment (if any) an answer stands on.
 *
 * The LLM names the same file several ways (upload basename ``Договор_….docx``,
 * prose title ``Договор ….docx``, bracket echo ``[file.pdf]``); the fingerprint
 * collapses those spellings, so the matcher compares identity, not spelling.
 *
 * Used for: the primary under-answer file card, source-chip lookup, and the
 * «Все файлы» card. That last one is the audit C3 fix: the card belongs to the
 * answer, so sticky thread attachments alone must not paint it.
 */
import { sourceRefFingerprint } from './attachments';

export interface ThreadAttachmentRef {
  id: string;
  filename: string;
}

/** Does one thread row answer to the name the LLM cited? */
export function attachmentMatchesSourceRef(file: ThreadAttachmentRef, ref: string): boolean {
  const refFp = sourceRefFingerprint(ref);
  const fileFp = sourceRefFingerprint(file.filename);
  return (
    file.filename === ref ||
    (Boolean(refFp) && refFp === fileFp) ||
    ref.endsWith(file.filename) ||
    file.filename.endsWith(ref)
  );
}

/** First thread row cited by the answer, in citation order. */
export function findCitedThreadAttachment(
  refs: readonly string[],
  files: readonly ThreadAttachmentRef[]
): ThreadAttachmentRef | null {
  for (const ref of refs) {
    const match = files.find(file => attachmentMatchesSourceRef(file, ref));
    if (match) return match;
  }
  return null;
}

/**
 * One answer's file affordances, resolved together so they cannot disagree:
 * the primary pill and the «Все файлы» pill both come from this object, and
 * both mean "this answer cited a row the thread rail can open".
 */
export interface AnswerFiles {
  primaryFile: ThreadAttachmentRef | null;
  showAllFilesCard: boolean;
}

export function resolveAnswerFiles(input: {
  answerSourceNames: readonly string[];
  threadAttachments: readonly ThreadAttachmentRef[];
}): AnswerFiles {
  const primaryFile = findCitedThreadAttachment(input.answerSourceNames, input.threadAttachments);
  return { primaryFile, showAllFilesCard: primaryFile !== null };
}

/**
 * «Все файлы» under the answer lists the thread, so it may appear only when
 * this turn actually cited a file that list can open. A turn that read nothing
 * (or cited a file outside the thread) gets no card: otherwise the pill claims
 * sources the answer never used, and the rail it opens would not contain them.
 */
export function shouldShowAllFilesCard(input: {
  answerSourceNames: readonly string[];
  threadAttachments: readonly ThreadAttachmentRef[];
}): boolean {
  return resolveAnswerFiles(input).showAllFilesCard;
}
