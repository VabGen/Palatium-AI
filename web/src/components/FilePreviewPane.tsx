/**
 * kimi.ai right-rail: «Все файлы» list + PDF/image preview.
 * Toolbar mirrors live kimi artifact-header: Sidebar · title · Expand · Zoom± · Download · Close.
 *
 * DOCX/XLSX/CSV/Markdown/plain text never download a parser to the browser: the server
 * projects the stored bytes into the answer block union and this pane paints them with
 * ``BlockRenderer`` (the same renderer the answer body uses). A file the server cannot
 * project (PDF, archives, corrupt bytes) keeps the download affordance instead.
 */
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  fetchAttachmentPreview,
  issueAttachmentDownload,
  type AttachmentPreviewDocument,
  type AttachmentPreviewNote,
} from '../api/client';
import { AttachmentFileIcon, attachmentFileKind } from '../icons/fileTypeIcons';
import {
  IconCompress,
  IconDownload,
  IconExpand,
  IconLoader,
  IconPanelLeft,
  IconX,
  IconZoomIn,
  IconZoomOut,
} from '../icons/kimiStroke';
import { getI18nLocale, t } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import type { ContentDocument } from '../types/contentDocument';
import { BlockRenderer } from './BlockRenderer';

const PdfConsole = lazy(() => import('./PdfConsole').then(mod => ({ default: mod.PdfConsole })));

export type ThreadFileItem = {
  id: string;
  filename: string;
  meta: string;
};

export type FilePreviewPaneProps = {
  mode: 'list' | 'preview';
  files: readonly ThreadFileItem[];
  /** Active file when mode === 'preview'. */
  attachmentId?: string | null;
  filename?: string | null;
  /** Citation deep-link: open PDF on this 1-based page when known. */
  initialPage?: number | null;
  userId: string;
  orgId: string;
  onClose: () => void;
  onSelectFile: (id: string, filename: string) => void;
  onShowList: () => void;
  /**
   * Project KB path: request HITL index into ``knowledge.*`` (mode=index approve).
   * Omit when the thread is not under a project — chat attach must not silent-ingest.
   */
  onIndexToKnowledge?: (id: string, filename: string) => void;
  /** Attachment ids whose index request is in flight (HITL card mint). */
  indexingAttachmentIds?: ReadonlySet<string>;
  /**
   * Outside a project: show a disabled index control with the project-only hint.
   * Never enables ingest — product scope stays project-bound.
   */
  indexRequiresProject?: boolean;
};

type PreviewKind = 'pdf' | 'image' | 'other';

const EMPTY_INDEX_IDS: ReadonlySet<string> = new Set();

const ZOOM_MIN = 0.5;
const ZOOM_MAX = 2.5;
const ZOOM_STEP = 0.25;

function previewKindFor(name: string): PreviewKind {
  const kind = attachmentFileKind(name);
  if (kind === 'pdf') return 'pdf';
  if (kind === 'image') return 'image';
  return 'other';
}

/**
 * Machine code → the line that names what the projection left out.
 *
 * The server never drops a part silently; this map is the other half of that contract.
 * An unmapped code (a newer server) renders nothing rather than a raw code in the rail.
 */
const PREVIEW_NOTE_KEY: Readonly<Record<string, MessageKey>> = {
  images_omitted: 'attach.previewNote.imagesOmitted',
  rows_truncated: 'attach.previewNote.rowsTruncated',
  columns_truncated: 'attach.previewNote.columnsTruncated',
  cells_truncated: 'attach.previewNote.cellsTruncated',
  sheets_truncated: 'attach.previewNote.sheetsTruncated',
  blocks_truncated: 'attach.previewNote.blocksTruncated',
  text_truncated: 'attach.previewNote.textTruncated',
};

function previewNoteCopy(note: AttachmentPreviewNote): string | null {
  const key = PREVIEW_NOTE_KEY[note];
  return key ? t(key) : null;
}

/** HTTP status of a client failure without importing the error class (keeps mocks light). */
function httpStatusOf(err: unknown): number | null {
  const status = (err as { status?: unknown } | null)?.status;
  return typeof status === 'number' ? status : null;
}

/** Blocks need the answer envelope; a preview has no answer semantics, so they stay empty. */
function projectionDocument(projection: AttachmentPreviewDocument): ContentDocument {
  return {
    schema_version: 1,
    locale: getI18nLocale(),
    title: projection.title,
    blocks: projection.blocks,
    actions: [],
    meta: { confidence: 1, requires_review: false, source_refs: [] },
  };
}

function clampZoom(value: number): number {
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(value * 100) / 100));
}

type PreviewBodyProps = {
  attachmentId: string;
  filename: string;
  initialPage?: number | null;
  userId: string;
  orgId: string;
  files: readonly ThreadFileItem[];
  onClose: () => void;
  onShowList: () => void;
};

function clampPage(page: number, count: number): number {
  if (count < 1) return 1;
  return Math.min(Math.max(page, 1), count);
}

/** Remount via `key={attachmentId}` so zoom / blob state reset without setState-in-effect. */
function PreviewBody({
  attachmentId,
  filename,
  initialPage = null,
  userId,
  orgId,
  files,
  onClose,
  onShowList,
}: PreviewBodyProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [projection, setProjection] = useState<AttachmentPreviewDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [zoom, setZoom] = useState(1);
  const [page, setPage] = useState(() =>
    typeof initialPage === 'number' && initialPage >= 1 ? initialPage : 1
  );
  const [pageCount, setPageCount] = useState(0);
  const [fullscreen, setFullscreen] = useState(false);
  const [showThumbs, setShowThumbs] = useState(true);
  const kind = previewKindFor(filename);

  const onPageCount = useCallback((count: number) => {
    setPageCount(count);
    setPage(current => clampPage(current, count));
  }, []);

  // Same attachment, new page target (a citation jump inside one file): adjust state
  // during render — React's documented pattern for "state reset on prop change". An effect
  // here would setState synchronously and cascade an extra render (`set-state-in-effect`,
  // 084). ``pageCount`` needs no dependency: ``onPageCount`` already clamps the page when
  // the count arrives.
  const [trackedInitialPage, setTrackedInitialPage] = useState(initialPage);
  if (initialPage !== trackedInitialPage) {
    setTrackedInitialPage(initialPage);
    if (typeof initialPage === 'number' && initialPage >= 1) {
      setPage(pageCount > 0 ? clampPage(initialPage, pageCount) : initialPage);
    }
  }

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

  useEffect(() => {
    let cancelled = false;
    let objectUrl: string | null = null;

    const loadBlob = async () => {
      const ticket = await issueAttachmentDownload(attachmentId, userId, orgId);
      const res = await fetch(ticket.download_url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      objectUrl = URL.createObjectURL(blob);
      if (cancelled) {
        URL.revokeObjectURL(objectUrl);
        objectUrl = null;
        return;
      }
      setBlobUrl(objectUrl);
    };

    const load = async () => {
      try {
        if (kind !== 'pdf' && kind !== 'image') {
          // Projection first: it is the cheap path for DOCX/XLSX/CSV/MD/TXT and needs no
          // bytes in this process. A refusal (415 unsupported / 422 unreadable) is not an
          // error the user can act on — the original download is.
          const projected = await fetchAttachmentPreview(attachmentId, userId, orgId);
          if (cancelled) return;
          setProjection(projected);
          return;
        }
        await loadBlob();
      } catch (err) {
        if (cancelled) return;
        if (kind !== 'pdf' && kind !== 'image') {
          try {
            await loadBlob();
            return;
          } catch {
            // Both paths refused: report the first failure below (the projection one).
          }
        }
        if (cancelled) return;
        const message =
          httpStatusOf(err) === 415
            ? t('attach.previewUnsupported')
            : err instanceof Error
              ? err.message
              : t('toast.downloadFailed');
        setError(message.slice(0, 160));
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [attachmentId, kind, orgId, userId]);

  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setFullscreen(false);
    };
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    document.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', onKey);
    };
  }, [fullscreen]);

  useEffect(() => {
    if (kind !== 'pdf' || pageCount < 1) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'ArrowLeft' || event.key === 'PageUp') {
        event.preventDefault();
        setPage(current => Math.max(1, current - 1));
      } else if (event.key === 'ArrowRight' || event.key === 'PageDown') {
        event.preventDefault();
        setPage(current => Math.min(pageCount, current + 1));
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [kind, pageCount]);

  const projectedDocument = useMemo(
    () => (projection ? projectionDocument(projection) : null),
    [projection]
  );

  const saveOriginal = useCallback(async () => {
    try {
      const ticket = await issueAttachmentDownload(attachmentId, userId, orgId);
      const anchor = document.createElement('a');
      anchor.href = ticket.download_url;
      anchor.download = filename;
      anchor.rel = 'noopener';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
    } catch (err) {
      const message = err instanceof Error ? err.message : t('toast.downloadFailed');
      setError(message.slice(0, 160));
    }
  }, [attachmentId, filename, orgId, userId]);

  const download = () => {
    // A projected document has no object URL in this process; the presigned ticket is
    // the same affordance the rail list uses, so one click still saves the original.
    if (!blobUrl) {
      void saveOriginal();
      return;
    }
    const anchor = document.createElement('a');
    anchor.href = blobUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  };

  // Zoom scales a rendered page or image; projected blocks reflow instead, so the
  // controls would be inert there and are disabled rather than pretending.
  const canZoom = kind === 'pdf' || kind === 'image';
  const canDownload = Boolean(blobUrl || projection);

  return (
    <aside
      className={`file-preview-pane artifact-pane${kind === 'pdf' ? ' is-pdf' : ''}${
        fullscreen ? ' is-fullscreen' : ''
      }`}
      part="file-preview"
      aria-label={t('attach.previewLabel', { name: filename })}
      data-zone="ZONE_BODY"
    >
      <header className="file-preview-pane__header">
        <div className="file-preview-pane__heading">
          {kind === 'pdf' && pageCount > 0 ? (
            <button
              type="button"
              className="file-preview-pane__tool"
              onClick={() => setShowThumbs(value => !value)}
              aria-label={t('attach.previewThumbs')}
              title={t('attach.previewThumbs')}
              aria-pressed={showThumbs}
            >
              <IconPanelLeft size={20} />
            </button>
          ) : files.length > 0 ? (
            <button
              type="button"
              className="file-preview-pane__tool"
              onClick={onShowList}
              aria-label={t('attach.filesInChat')}
              title={t('attach.filesInChat')}
            >
              <IconPanelLeft size={20} />
            </button>
          ) : null}
          <h2 className="file-preview-pane__title" title={filename}>
            {filename}
          </h2>
        </div>
        <div className="file-preview-pane__actions">
          <button
            type="button"
            className="file-preview-pane__tool"
            onClick={() => setFullscreen(value => !value)}
            aria-label={
              fullscreen ? t('attach.previewFullscreenExit') : t('attach.previewFullscreen')
            }
            title={fullscreen ? t('attach.previewFullscreenExit') : t('attach.previewFullscreen')}
            aria-pressed={fullscreen}
          >
            {fullscreen ? <IconCompress size={20} /> : <IconExpand size={20} />}
          </button>
          <button
            type="button"
            className="file-preview-pane__tool"
            onClick={() => setZoom(value => clampZoom(value - ZOOM_STEP))}
            disabled={!canZoom || zoom <= ZOOM_MIN}
            aria-label={t('attach.previewZoomOut')}
            title={t('attach.previewZoomOut')}
          >
            <IconZoomOut size={20} />
          </button>
          <button
            type="button"
            className="file-preview-pane__tool"
            onClick={() => setZoom(value => clampZoom(value + ZOOM_STEP))}
            disabled={!canZoom || zoom >= ZOOM_MAX}
            aria-label={t('attach.previewZoomIn')}
            title={t('attach.previewZoomIn')}
          >
            <IconZoomIn size={20} />
          </button>
          <button
            type="button"
            className="file-preview-pane__tool"
            onClick={download}
            disabled={!canDownload}
            aria-label={t('attach.download')}
            title={t('attach.download')}
          >
            <IconDownload size={20} />
          </button>
          <button
            ref={closeRef}
            type="button"
            className="file-preview-pane__tool"
            onClick={onClose}
            aria-label={t('attach.previewClose')}
            title={t('attach.previewClose')}
          >
            <IconX size={20} />
          </button>
        </div>
      </header>

      <div className="file-preview-pane__body">
        {loading ? (
          <div className="file-preview-pane__state" role="status">
            <IconLoader size={20} className="spin" />
            <span>{t('attach.previewLoading')}</span>
          </div>
        ) : error ? (
          <div className="file-preview-pane__state" role="alert">
            <AttachmentFileIcon kind={attachmentFileKind(filename)} size={48} />
            <p>{error}</p>
            <button type="button" className="file-preview-pane__retry" onClick={onClose}>
              {t('attach.previewClose')}
            </button>
          </div>
        ) : projectedDocument && projection ? (
          projection.blocks.length === 0 ? (
            <div className="file-preview-pane__state">
              <AttachmentFileIcon kind={attachmentFileKind(filename)} size={56} />
              <p className="file-preview-pane__name">{filename}</p>
              <p>{t('attach.previewEmpty')}</p>
              <button type="button" className="file-preview-pane__retry" onClick={download}>
                {t('attach.download')}
              </button>
            </div>
          ) : (
            <div className="file-preview-pane__viewport file-preview-pane__viewport--document">
              <div className="file-preview-pane__document">
                <BlockRenderer document={projectedDocument} widgetSurface="pane" />
              </div>
              {projection.notes.length > 0 ? (
                <footer className="file-preview-pane__notes">
                  {projection.notes.map(note => {
                    const copy = previewNoteCopy(note);
                    return copy ? <p key={note}>{copy}</p> : null;
                  })}
                </footer>
              ) : null}
            </div>
          )
        ) : blobUrl && kind === 'pdf' ? (
          <Suspense
            fallback={
              <div className="file-preview-pane__state" role="status">
                <IconLoader size={20} className="spin" />
                <span>{t('attach.previewLoading')}</span>
              </div>
            }
          >
            <PdfConsole
              blobUrl={blobUrl}
              page={page}
              zoom={zoom}
              rotation={0}
              showThumbs={showThumbs}
              onPageCount={onPageCount}
              onPageChange={setPage}
            />
          </Suspense>
        ) : blobUrl && kind === 'image' ? (
          <div className="file-preview-pane__viewport">
            <img
              className="file-preview-pane__image"
              src={blobUrl}
              alt={filename}
              style={{ transform: `scale(${zoom})`, transformOrigin: 'center center' }}
            />
          </div>
        ) : blobUrl ? (
          <div className="file-preview-pane__state">
            <AttachmentFileIcon kind={attachmentFileKind(filename)} size={56} />
            <p className="file-preview-pane__name">{filename}</p>
            <button type="button" className="file-preview-pane__retry" onClick={download}>
              {t('attach.download')}
            </button>
          </div>
        ) : null}
      </div>
    </aside>
  );
}

function IndexToKnowledgeButton({
  filename,
  pending,
  projectOnly,
  onClick,
}: {
  filename: string;
  pending: boolean;
  projectOnly: boolean;
  onClick?: () => void;
}) {
  const disabled = projectOnly || pending || !onClick;
  const label = projectOnly
    ? t('attach.indexProjectOnly')
    : pending
      ? t('attach.indexPending')
      : t('attach.indexToKnowledgeNamed', { name: filename });
  return (
    <button
      type="button"
      className="file-preview-pane__index"
      disabled={disabled}
      aria-busy={pending || undefined}
      aria-label={label}
      title={label}
      onClick={onClick}
    >
      {pending ? t('attach.indexPending') : t('attach.indexToKnowledge')}
    </button>
  );
}

export function FilePreviewPane({
  mode,
  files,
  attachmentId = null,
  filename = null,
  initialPage = null,
  userId,
  orgId,
  onClose,
  onSelectFile,
  onShowList,
  onIndexToKnowledge,
  indexingAttachmentIds,
  indexRequiresProject = false,
}: FilePreviewPaneProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const pendingIds = indexingAttachmentIds ?? EMPTY_INDEX_IDS;

  useEffect(() => {
    if (mode !== 'list') return;
    closeRef.current?.focus();
  }, [mode]);

  const downloadAll = useCallback(async () => {
    for (const file of files) {
      try {
        const ticket = await issueAttachmentDownload(file.id, userId, orgId);
        const anchor = document.createElement('a');
        anchor.href = ticket.download_url;
        anchor.download = file.filename;
        anchor.rel = 'noopener';
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      } catch {
        // Per-file failure: continue the rest; toast would spam on partial sets.
      }
    }
  }, [files, orgId, userId]);

  if (mode === 'preview' && attachmentId && filename) {
    return (
      <PreviewBody
        key={attachmentId}
        attachmentId={attachmentId}
        filename={filename}
        initialPage={initialPage}
        userId={userId}
        orgId={orgId}
        files={files}
        onClose={onClose}
        onShowList={onShowList}
      />
    );
  }

  return (
    <aside
      className="file-preview-pane artifact-pane"
      part="file-preview"
      aria-label={t('attach.allFiles')}
      data-zone="ZONE_BODY"
    >
      <header className="file-preview-pane__header">
        <h2 className="file-preview-pane__title">{t('attach.allFiles')}</h2>
        <div className="file-preview-pane__actions">
          {files.length > 0 ? (
            <button
              type="button"
              className="file-preview-pane__tool"
              onClick={() => void downloadAll()}
              aria-label={t('attach.downloadAll')}
              title={t('attach.downloadAll')}
            >
              <IconDownload size={20} />
            </button>
          ) : null}
          <button
            ref={closeRef}
            type="button"
            className="file-preview-pane__tool"
            onClick={onClose}
            aria-label={t('attach.previewClose')}
            title={t('attach.previewClose')}
          >
            <IconX size={20} />
          </button>
        </div>
      </header>
      <div className="file-preview-pane__body file-preview-pane__body--list">
        {files.length === 0 ? (
          <div className="file-preview-pane__state">
            <p>{t('attach.filesEmpty')}</p>
          </div>
        ) : (
          <ul className="file-preview-pane__list">
            {files.map(file => (
              <li key={file.id} className="file-preview-pane__row">
                <button
                  type="button"
                  className="file-preview-pane__item"
                  onClick={() => onSelectFile(file.id, file.filename)}
                >
                  <span className="file-preview-pane__item-icon" aria-hidden>
                    <AttachmentFileIcon kind={attachmentFileKind(file.filename)} size={40} />
                  </span>
                  <span className="file-preview-pane__item-text">
                    <span className="file-preview-pane__item-name">{file.filename}</span>
                    <span className="file-preview-pane__item-meta">{file.meta}</span>
                  </span>
                </button>
                {onIndexToKnowledge || indexRequiresProject ? (
                  <IndexToKnowledgeButton
                    filename={file.filename}
                    pending={pendingIds.has(file.id)}
                    projectOnly={indexRequiresProject && !onIndexToKnowledge}
                    onClick={
                      onIndexToKnowledge
                        ? () => onIndexToKnowledge(file.id, file.filename)
                        : undefined
                    }
                  />
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </aside>
  );
}
