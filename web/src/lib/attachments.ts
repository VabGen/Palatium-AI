import {
  INTENT_ATTACHMENT_LIMIT,
  completeAttachmentUpload,
  fetchAttachment,
  finalizeAttachmentChunks,
  initAttachmentUpload,
  putAttachmentBytes,
  putAttachmentChunk,
  uploadAttachmentViaApi,
} from '../api/client';
import type { AttachmentResponse } from '../api/client';
import { t } from '../i18n';
import { formatFileSize } from './formatFileSize';

/**
 * Browser-side door to the attachment intake API (`docs/runbook.md` §16).
 *
 * The server stays the authority: it re-validates the size cap, the MIME↔extension
 * pair and runs the scan/parse/injection pipeline. Everything here is early feedback
 * so an obviously unusable file never costs a round-trip — never the only check (020).
 */

/** Mirror of `_MEDIA_EXTENSIONS` in `domain/attachments/policies.py`, as a UI filter. */
const MEDIA_EXTENSIONS: Readonly<Record<string, readonly string[]>> = {
  'application/pdf': ['.pdf'],
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': ['.pptx'],
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/png': ['.png'],
  'image/webp': ['.webp'],
  'text/csv': ['.csv'],
  'text/html': ['.html', '.htm'],
  'text/markdown': ['.md'],
  'text/plain': ['.txt', '.log'],
};

/** Mirrors the `ATTACHMENTS_*` defaults; the server enforces the real numbers. */
export const MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024;

/**
 * Part size for resumable API uploads (`ATTACHMENTS_MAX_CHUNK_BYTES`, default 8 MiB).
 * Files larger than this go through ``/chunks/{i}`` + finalize instead of a single
 * ``PUT /content`` — reverse proxies and in-memory stores handle parts more reliably.
 */
export const UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024;

/**
 * How long one ``POST /complete`` round-trip may stay open before the chip stops
 * waiting on that request and polls the row instead. The pipeline is synchronous
 * (scan → parse → OCR → gates), and OCR on a scanned PDF is minutes, not seconds.
 */
export const ATTACHMENT_COMPLETE_TIMEOUT_MS = 180_000;

/** Poll cadence after the request budget is spent. */
export const ATTACHMENT_STATUS_POLL_INTERVAL_MS = 2_000;

/**
 * Poll ceiling (~5 min). A pipeline that never settles must surface as an error
 * instead of an endless "проверка файла…" spinner — the abort is the only thing
 * the UI owns here; the server is the authority on the row's final state.
 * Request budget + poll ceiling outlive the server's parse ceiling, so the client
 * gives up strictly after the backend has already answered.
 */
export const ATTACHMENT_STATUS_POLL_LIMIT = 150;

/** Statuses that still mean "the pipeline has not answered yet". */
const IN_FLIGHT_STATUSES: ReadonlySet<AttachmentResponse['status']> = new Set([
  'pending',
  'uploaded',
  'scanning',
]);

/**
 * Paste longer than this becomes a ``text/plain`` attachment chip (mode=attach),
 * not intent ``text``. Aligns with ChatGPT-class auto-convert; the hard chat
 * cap remains ``INTENT_TEXT_LIMIT`` (32_000) in ``api/client.ts``.
 */
export const AUTO_ATTACH_CHARS = 10_000;

/**
 * Attachment count per turn.
 *
 * Source of truth is `ClassifyIntentRequest.attachment_ids` in
 * `presentation/api/routers/intents.py` (`max_length=5`); it reaches this module
 * through `INTENT_ATTACHMENT_LIMIT` in `api/client.ts`. Editing one file (not
 * three) is the point — the constant lives where the contract is documented.
 */
export const MAX_ATTACHMENTS_PER_TURN = INTENT_ATTACHMENT_LIMIT;

export const MAX_ATTACHMENT_LABEL = '50 MB';

/** `accept` attribute for the file picker: extensions only, since browsers lie about MIME. */
export const ATTACHMENT_ACCEPT = Object.values(MEDIA_EXTENSIONS).flat().join(',');

export type UploadTarget = {
  threadId: string;
  userId: string;
  orgId: string;
  /** When set, upload uses ``mode=index`` and scopes knowledge to this project (G09). */
  projectId?: string;
};

/** Tabular files eligible for local ADA HITL analysis (G15).
 *
 * Paste-origin ``pasted-text_*.txt`` is NOT tabular — do not offer «Анализ таблицы».
 */
export function isTabularAttachmentFilename(filename: string): boolean {
  const lower = filename.toLowerCase();
  if (lower.startsWith('pasted-text_') || lower.startsWith('pasted_text_')) {
    return false;
  }
  return lower.endsWith('.csv') || lower.endsWith('.xlsx') || lower.endsWith('.tsv');
}

/** Mirror of domain ``sanitize_source_refs`` — hide ``file#id8#pN`` noise in chips. */
const UUID = '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}';
const SOURCE_REF_PARTS = /^(?<name>.+?)(?:#(?<id>[0-9a-fA-F]{8}))?(?:#p(?<page>\d+))?$/i;
const BARE_UUID = new RegExp(`^${UUID}$`);
const ATTACHMENT_UUID_ONLY = new RegExp(`^attachment:(?<id>${UUID})$`, 'i');
const ATTACHMENT_PREFIX = new RegExp(`^attachment:(?:(?<id>${UUID}):)?(?<rest>.+)$`, 'i');

/**
 * Wire-format provenance stamp from ``AttributionPolicy`` (Python SoT).
 * Kept in ``meta.source_refs`` for clients; never render as a file chip.
 */
export const MEMORY_SOURCE_MARKER = 'from memory';

export function isInternalSourceRef(ref: string): boolean {
  return ref.trim().toLowerCase() === MEMORY_SOURCE_MARKER;
}

/**
 * LLM often wraps filenames as markdown ``[Скан 1.pdf]`` / ``[file](…)`` —
 * those must fingerprint as the same chip as the upload basename.
 */
function stripSourceRefDecorators(label: string): string {
  let text = label.trim();
  const md = /^\[([^\]]+)\](?:\([^)]*\))?$/.exec(text);
  if (md?.[1]) text = md[1].trim();
  text = text
    .replace(/^[[「『"'«]+/, '')
    .replace(/["'»」』\]]+$/, '')
    .trim();
  return text;
}

function normalizeSourceRefLabel(label: string): string | null {
  const text = stripSourceRefDecorators(label);
  if (
    !text ||
    isInternalSourceRef(text) ||
    BARE_UUID.test(text) ||
    ATTACHMENT_UUID_ONLY.test(text)
  ) {
    return null;
  }
  const prefixed = ATTACHMENT_PREFIX.exec(text);
  if (prefixed) {
    const rest = stripSourceRefDecorators(prefixed.groups?.rest?.trim() ?? '');
    if (!rest || BARE_UUID.test(rest) || isInternalSourceRef(rest)) return null;
    return rest;
  }
  return text;
}

/**
 * Chip identity for one logical file: LLM often emits both the upload basename
 * (``Договор_….docx``) and a prose title (``Договор ….docx``). Those must be
 * one chip, not two. Also collapses ``[file.pdf]`` ↔ ``file.pdf``.
 */
export function sourceRefFingerprint(name: string): string {
  const text = stripSourceRefDecorators(name);
  if (!text) return '';
  if (/^https?:\/\//i.test(text)) return text.toLowerCase();
  return text.toLowerCase().replace(/[_\s]+/g, ' ');
}

/** Prefer filesystem-like basenames (underscores) over spaced prose titles. */
export function preferSourceRefLabel(current: string, candidate: string): string {
  const score = (value: string): number =>
    (value.includes('_') ? 2 : 0) + (/\s/.test(value) ? 0 : 1);
  return score(candidate) > score(current) ? candidate : current;
}

/**
 * Collapse LLM filenames + internal citation ids/pages into unique user-facing chips.
 * Keeps ``name#id8`` only when the same file (fingerprint) appears with different ids.
 * Drops fence echoes like ``attachment:<uuid>``.
 * Also collapses space↔underscore aliases of the same basename.
 */
export function displaySourceRefs(refs: readonly string[]): string[] {
  const parsed: Array<{ name: string; id: string; fp: string }> = [];
  for (const raw of refs) {
    const normalized = normalizeSourceRefLabel(raw);
    if (!normalized || normalized.toLowerCase().startsWith('attachment:')) continue;
    const match = SOURCE_REF_PARTS.exec(normalized);
    const name = match?.groups?.name?.trim();
    if (!name) continue;
    const fp = sourceRefFingerprint(name);
    if (!fp) continue;
    parsed.push({ name, id: (match?.groups?.id ?? '').toLowerCase(), fp });
  }

  const preferred = new Map<string, string>();
  const idsByFp = new Map<string, Set<string>>();
  for (const item of parsed) {
    preferred.set(item.fp, preferSourceRefLabel(preferred.get(item.fp) ?? item.name, item.name));
    if (!item.id) continue;
    const bucket = idsByFp.get(item.fp) ?? new Set<string>();
    bucket.add(item.id);
    idsByFp.set(item.fp, bucket);
  }

  const out: string[] = [];
  const seen = new Set<string>();
  for (const item of parsed) {
    const name = preferred.get(item.fp) ?? item.name;
    const needsId = (idsByFp.get(item.fp)?.size ?? 0) > 1;
    if (needsId) {
      if (!item.id) continue;
      const display = `${name}#${item.id}`;
      if (seen.has(display)) continue;
      seen.add(display);
      out.push(display);
      continue;
    }
    if (seen.has(item.fp)) continue;
    seen.add(item.fp);
    out.push(name);
  }
  return out;
}

export type AttachmentDraft = {
  /** Stable client-side key; survives the swap to the server id (no React key churn). */
  localId: string;
  /** Set once the server issued the row; only then can the file enter a turn. */
  serverId?: string;
  filename: string;
  sizeBytes: number;
  /** ``scanning`` = bytes landed, AV/parse in flight; send stays blocked. */
  status: 'uploading' | 'scanning' | 'ready' | 'failed';
  error?: string;
  /** Present when the chip came from a long paste — enables «show in field». */
  sourceText?: string;
  origin?: 'paste' | 'file';
  pageCount?: number | null;
  /** Server intake mode — ``index`` enables project KB HITL. */
  mode?: 'attach' | 'index';
  /** Server pipeline reason when ``status === 'failed'`` (for quarantine restore UX). */
  rejectionReason?: string | null;
  /** Server attachment status (quarantined vs rejected) for restore eligibility. */
  serverStatus?: AttachmentResponse['status'];
  /** HITL restore card already requested for this chip. */
  restoreRequested?: boolean;
  /** Server G06 flag — extracted text looked like PII. */
  containsPii?: boolean;
  /**
   * Local ``URL.createObjectURL`` for image thumbs in the composer.
   * Revoke via ``revokeAttachmentPreview`` when the chip leaves staging.
   */
  previewUrl?: string;
};

/** Drop a chip's object-URL thumb (no-op when absent). */
export function revokeAttachmentPreview(chip: AttachmentDraft): void {
  if (chip.previewUrl) URL.revokeObjectURL(chip.previewUrl);
}

/** Revoke every staged image preview (clear / unmount). */
export function revokeAttachmentPreviews(chips: readonly AttachmentDraft[]): void {
  for (const chip of chips) revokeAttachmentPreview(chip);
}

/** Injection refuse only — manager HITL can re-admit with masked text (W5 G12). */
export function canRequestQuarantineRestore(attachment: AttachmentResponse): boolean {
  return (
    (attachment.status === 'quarantined' || attachment.status === 'rejected') &&
    attachment.rejection_reason === 'injection_detected'
  );
}

/** Chip-side mirror of ``canRequestQuarantineRestore`` after upload. */
export function canRequestChipQuarantineRestore(chip: AttachmentDraft): boolean {
  return (
    Boolean(chip.serverId) &&
    !chip.restoreRequested &&
    chip.rejectionReason === 'injection_detected' &&
    (chip.serverStatus === 'quarantined' || chip.serverStatus === 'rejected')
  );
}

/** Whether clipboard/composer text must leave the intent field and become a file. */
export function shouldAutoAttachText(text: string): boolean {
  return text.length > AUTO_ATTACH_CHARS;
}

/**
 * Whether a *submit* must carry its text as a file instead of inline prose.
 *
 * The server applies the same boundary (`domain/policies/turn_input.py` →
 * `route_text_from_chat`) and answers `422 long_ask_needs_attachment` for a
 * document-sized ask with no attachment, so prose typed rather than pasted used to
 * dead-end in an error the person could not act on. The composer converts on submit
 * exactly as it converts on paste: one threshold, two entry points.
 *
 * `attachmentCount` is the number of *ready* chips travelling with this turn — a failed
 * or still-uploading chip does not accompany the request, so it cannot carry the words.
 */
export function shouldAttachOnSubmit(text: string, attachmentCount: number): boolean {
  if (attachmentCount > 0) return false;
  return shouldAutoAttachText(text);
}

/** UTF-8 byte length of ``text`` (attachment size gate uses bytes, not chars). */
export function utf8ByteLength(text: string): number {
  return new TextEncoder().encode(text).byteLength;
}

/** Local date stamp for pasted-text filenames (YYYY-MM-DD, calendar local). */
export function pastedTextDateStamp(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export function pastedTextFilename(now: Date = new Date()): string {
  return `pasted-text_${pastedTextDateStamp(now)}.txt`;
}

/**
 * Build a ``text/plain`` File for the existing upload path.
 * Returns ``null`` when empty or over the attachment byte cap (caller toasts).
 */
export function createPastedTextFile(text: string, now: Date = new Date()): File | null {
  if (text.length === 0) return null;
  if (utf8ByteLength(text) > MAX_ATTACHMENT_BYTES) return null;
  return new File([text], pastedTextFilename(now), { type: 'text/plain' });
}

export function formatAttachmentSize(sizeBytes: number): string {
  return formatFileSize(sizeBytes);
}

export function extensionOf(name: string): string {
  const dot = name.lastIndexOf('.');
  if (dot <= 0) return '';
  return name.slice(dot).toLowerCase();
}

/** Stem without extension — kimi.ai file card title line. */
export function attachmentDisplayName(filename: string): string {
  const ext = extensionOf(filename);
  if (!ext) return filename;
  return filename.slice(0, -ext.length) || filename;
}

/** Uppercase type mark for Kimi preview cards (`PDF`, `DOCX`). */
export function attachmentTypeLabel(filename: string): string {
  return extensionOf(filename).replace(/^\./, '').toUpperCase();
}

/** kimi.ai meta line: `DOCX 70 KB` / `PDF 119.04 KB`. */
export function attachmentChipMeta(filename: string, sizeBytes: number): string {
  const ext = attachmentTypeLabel(filename);
  const size = formatAttachmentSize(sizeBytes);
  return ext ? `${ext} ${size}` : size;
}

/**
 * Resolve the media type to declare at intake.
 *
 * Browsers report an empty `File.type` for some extensions (`.md`, `.log`) and can
 * report a type that disagrees with the name, so the extension registry is the
 * fallback and a mismatch resolves to `null` (refuse) instead of a doomed request.
 */
export function resolveMimeType(file: File): string | null {
  const declared = (file.type || '').toLowerCase();
  const extension = extensionOf(file.name);
  // `Object.hasOwn`, а не truthiness: `File.type` приходит из чужой страницы, и
  // declared="constructor" дал бы `Object` — `.includes` на нём бросил бы TypeError
  // прямо в обработчике выбора файла (хост-контекст недоверенный, 020).
  if (declared && Object.hasOwn(MEDIA_EXTENSIONS, declared)) {
    return MEDIA_EXTENSIONS[declared].includes(extension) ? declared : null;
  }
  const match = Object.entries(MEDIA_EXTENSIONS).find(([, extensions]) =>
    extensions.includes(extension)
  );
  return match?.[0] ?? null;
}

/** Refusal copy for a file that cannot be uploaded at all, or `null` when it may go. */
export function attachmentRefusalReason(file: File): string | null {
  if (file.size <= 0) return t('attach.empty');
  if (file.size > MAX_ATTACHMENT_BYTES) return t('attach.tooLarge', { size: MAX_ATTACHMENT_LABEL });
  if (resolveMimeType(file) === null) return t('attach.unsupportedType');
  return null;
}

/** Reason an attachment never became usable; `null` for a ready/indexed row. */
export function refusalLabel(attachment: AttachmentResponse): string | null {
  if (attachment.status === 'ready' || attachment.status === 'indexed') return null;
  switch (attachment.rejection_reason) {
    case 'size_invalid':
      return t('attach.empty');
    case 'size_exceeded':
      return t('attach.tooLarge', { size: MAX_ATTACHMENT_LABEL });
    case 'mime_not_allowed':
      return t('attach.typeNotAccepted');
    case 'extension_mismatch':
      return t('attach.extensionMismatch');
    case 'mime_mismatch':
      return t('attach.mimeMismatch');
    case 'active_content':
      return t('attach.activeContent');
    case 'image_too_large':
      return t('attach.imageTooLarge');
    case 'filename_invalid':
      return t('attach.filenameInvalid');
    case 'turn_limit_exceeded':
      return t('attach.turnLimit', { count: MAX_ATTACHMENTS_PER_TURN });
    case 'not_uploaded':
      return t('attach.notUploaded');
    case 'malware_detected':
      return t('attach.malware');
    case 'scan_failed':
      return t('attach.scanFailed');
    case 'injection_detected':
      return t('attach.injection');
    case 'parse_failed':
      return t('attach.parseFailed');
    default:
      return t('attach.refused');
  }
}

export type ChunkRange = {
  index: number;
  start: number;
  end: number;
};

/** Byte ranges ``[start, end)`` for a resumable upload; empty when ``sizeBytes <= 0``. */
export function planChunkRanges(
  sizeBytes: number,
  chunkBytes: number = UPLOAD_CHUNK_BYTES
): ChunkRange[] {
  if (sizeBytes <= 0 || chunkBytes <= 0) return [];
  const ranges: ChunkRange[] = [];
  for (let start = 0, index = 0; start < sizeBytes; start += chunkBytes, index += 1) {
    ranges.push({ index, start, end: Math.min(start + chunkBytes, sizeBytes) });
  }
  return ranges;
}

/** True when the API path should stage parts instead of a single ``PUT /content``. */
export function shouldUseChunkedUpload(
  sizeBytes: number,
  chunkBytes: number = UPLOAD_CHUNK_BYTES
): boolean {
  return sizeBytes > chunkBytes;
}

/**
 * Deliver bytes through the API: one ``PUT /content`` for small files, or
 * ``POST /chunks/{i}`` + finalize when larger than ``UPLOAD_CHUNK_BYTES`` (W4 G08).
 */
async function deliverBytesViaApi(
  attachmentId: string,
  file: File,
  mimeType: string,
  target: UploadTarget
): Promise<void> {
  if (!shouldUseChunkedUpload(file.size)) {
    await uploadAttachmentViaApi(attachmentId, file, mimeType, target.userId, target.orgId);
    return;
  }

  const ranges = planChunkRanges(file.size);
  for (const range of ranges) {
    const part = file.slice(range.start, range.end);
    await putAttachmentChunk(attachmentId, range.index, part, target.userId, target.orgId);
  }
  await finalizeAttachmentChunks(attachmentId, ranges.length, target.userId, target.orgId);
}

/**
 * Wait for a row the pipeline owns to reach a terminal status.
 *
 * Reads through an injected callback so the retry/ceiling logic is unit-testable
 * without mocking the HTTP client (084: network mocks belong to MSW).
 */
export async function pollAttachmentUntilSettled(
  read: () => Promise<AttachmentResponse>,
  options: {
    limit?: number;
    intervalMs?: number;
    sleep?: (ms: number) => Promise<void>;
  } = {}
): Promise<AttachmentResponse> {
  const limit = options.limit ?? ATTACHMENT_STATUS_POLL_LIMIT;
  const intervalMs = options.intervalMs ?? ATTACHMENT_STATUS_POLL_INTERVAL_MS;
  const sleep =
    options.sleep ?? ((ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms)));
  for (let attempt = 0; attempt < limit; attempt += 1) {
    await sleep(intervalMs);
    const row = await read();
    if (!IN_FLIGHT_STATUSES.has(row.status)) return row;
  }
  throw new Error(t('attach.processingTimeout'));
}

/**
 * ``POST /complete`` with a bounded wait.
 *
 * Aborting the request does **not** cancel the server-side pipeline, so a client
 * timeout is not a failure: switch to polling the row and let the server answer.
 * That keeps the chip honest either way — it never spins on a request that is gone.
 */
async function completeWithWatchdog(
  attachmentId: string,
  target: UploadTarget
): Promise<AttachmentResponse> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ATTACHMENT_COMPLETE_TIMEOUT_MS);
  try {
    return await completeAttachmentUpload(
      attachmentId,
      target.userId,
      target.orgId,
      controller.signal
    );
  } catch (err) {
    if (!controller.signal.aborted) throw err;
    return pollAttachmentUntilSettled(() =>
      fetchAttachment(attachmentId, target.userId, target.orgId)
    );
  } finally {
    clearTimeout(timer);
  }
}

/**
 * init → PUT → complete, returning the row in its final pipeline state.
 *
 * The PUT transport follows the URL the server handed back: a real `http(s)` URL is
 * a presigned object-store target, while `memory://` marks a store with no HTTP
 * surface of its own (local dev), so the bytes go through the API instead. Both
 * paths end in the same `complete` call, which is what actually scans the file.
 *
 * On the API path, files larger than ``UPLOAD_CHUNK_BYTES`` use resumable chunks
 * (``/chunks/{i}`` + finalize) so reverse proxies never see a single 50 MB body.
 *
 * ``onPhase`` lets the UI flip the chip to ``scanning`` before the long complete
 * round-trip (W1 G04) without inventing a second upload path.
 */
export async function uploadAttachment(
  file: File,
  target: UploadTarget,
  onPhase?: (phase: 'uploading' | 'scanning') => void
): Promise<AttachmentResponse> {
  const mimeType = resolveMimeType(file);
  if (mimeType === null) throw new Error(t('attach.unsupportedType'));
  // ``attach`` is dialog-bound by contract: the server refuses a missing thread (422),
  // and every later read is thread-scoped, so fail before spending an upload round-trip.
  if (!target.threadId.trim()) throw new Error(t('attach.noThread'));

  onPhase?.('uploading');
  const projectId = (target.projectId || '').trim() || undefined;
  const ticket = await initAttachmentUpload(
    {
      thread_id: target.threadId,
      filename: file.name,
      mime_type: mimeType,
      size_bytes: file.size,
      mode: projectId ? 'index' : 'attach',
      project_id: projectId,
    },
    target.userId,
    target.orgId
  );

  if (/^https?:/i.test(ticket.upload_url)) {
    try {
      await putAttachmentBytes(ticket.upload_url, file, mimeType);
    } catch {
      // The store is not reachable from this browser (off-network S3, wrong public
      // endpoint) or the presign expired. Re-send through the API: same row, same
      // cap, same scan/parse pipeline — a transport fallback, not a relaxed path.
      await deliverBytesViaApi(ticket.attachment_id, file, mimeType, target);
    }
  } else {
    await deliverBytesViaApi(ticket.attachment_id, file, mimeType, target);
  }

  onPhase?.('scanning');
  return completeWithWatchdog(ticket.attachment_id, target);
}
