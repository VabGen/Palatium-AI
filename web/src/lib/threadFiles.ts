import { attachmentChipMeta } from './attachments';
import type { AttachmentResponse } from '../api/client';

/** The composer chip fields this module reads; keeps the helper usable without the full draft. */
type StagedChipRef = { readonly serverId?: string | null };

/**
 * One row of the thread file list (Kimi «Все файлы»). `meta` is the chip meta line
 * (`DOCX 70 KB`), not a size number, because that is what the rail renders.
 */
export type ThreadFileRow = {
  id: string;
  filename: string;
  meta: string;
};

/** Attachment states the rail may list: a file you can actually open. */
const LISTABLE_STATUSES: ReadonlySet<AttachmentResponse['status']> = new Set(['ready', 'indexed']);

export type ThreadFileListInput = {
  /**
   * `GET /attachments?thread_id=` rows, newest first. `null` means "the list could
   * not be loaded" — never "the thread has no files", so the caller's fallback wins.
   */
  serverItems: readonly AttachmentResponse[] | null;
  /**
   * Files inferred from message payloads. Only used when the server list is
   * unavailable: once it answers, it is the authority on what exists and what
   * expired, and a message-derived row could contradict it.
   */
  fallback: readonly ThreadFileRow[];
  /** Chips staged in the composer that have no server row yet (newest of all). */
  staged: readonly ThreadFileRow[];
};

function dedupe(rows: readonly ThreadFileRow[]): ThreadFileRow[] {
  const seen = new Set<string>();
  const out: ThreadFileRow[] = [];
  for (const row of rows) {
    if (!row.id || seen.has(row.id)) continue;
    seen.add(row.id);
    out.push(row);
  }
  return out;
}

/**
 * Build the thread file list (ADR-0040 §5).
 *
 * The server owns the list; the client only prepends its own un-uploaded chips.
 * When the server cannot answer, the previous message-derived list is used so the
 * rail degrades instead of emptying itself.
 */
export function buildThreadFileList({
  serverItems,
  fallback,
  staged,
}: ThreadFileListInput): ThreadFileRow[] {
  if (serverItems === null) {
    return dedupe([...staged, ...fallback]);
  }
  const fromServer = serverItems
    .filter(item => LISTABLE_STATUSES.has(item.status))
    .map(item => ({
      id: item.attachment_id,
      filename: item.filename,
      meta: attachmentChipMeta(item.filename, item.size_bytes),
    }));
  return dedupe([...staged, ...fromServer]);
}

/**
 * Identity of the server rows the composer has staged.
 *
 * The server list is a **snapshot** read once per thread (ADR-0040 §5). A file that
 * finishes uploading *after* that read is missing from it, and the composer drops a
 * ready chip on send (staging only) — so without a re-read the paperclip would claim
 * the thread has no files. Callers re-read whenever this key changes.
 */
export function stagedAttachmentKey(chips: readonly StagedChipRef[]): string {
  const ids: string[] = [];
  const seen = new Set<string>();
  for (const chip of chips) {
    const id = chip.serverId?.trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    ids.push(id);
  }
  return ids.join('|');
}
