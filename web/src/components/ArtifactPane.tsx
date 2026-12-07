/**
 * Side pane for the object an answer points at (ADR 0006 §2).
 *
 * In Kimi Work the right panel is the *created object* — a widget, dashboard or
 * rendered file — and the card under the turn is only its pointer. So this pane
 * paints the object blocks alone: the prose, citations and export/copy actions of
 * the answer stay in the transcript where the answer actually is. Repeating them
 * here was the «same answer twice» defect (docs/slo.md, 2026-12-07).
 */
import { useEffect, useRef } from 'react';
import { IconX } from '../icons/kimiStroke';
import { t } from '../i18n';
import type { ContentDocument } from '../types/contentDocument';
import { BlockRenderer } from './BlockRenderer';

export type ArtifactPaneProps = {
  document: ContentDocument;
  messageId: string;
  onClose: () => void;
};

export function ArtifactPane({ document, messageId, onClose }: ArtifactPaneProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const title = document.title?.trim() || t('artifact.untitled');
  /*
   * Only reachable for widget-bearing documents (isArtifactWorthy), so the pane
   * paints the object blocks and leaves everything around them in the transcript.
   */
  const objectBlocks = document.blocks.filter(block => block.type === 'widget');
  const objectDocument: ContentDocument =
    objectBlocks.length > 0
      ? // The pane header already names the object — a second `<header>` in the body
        // would be the same duplication one level down.
        { ...document, title: null, blocks: objectBlocks }
      : document;

  useEffect(() => {
    closeRef.current?.focus();
  }, [messageId]);

  return (
    <aside
      className="artifact-pane"
      part="artifact"
      aria-label={t('artifact.paneLabel')}
      data-message-id={messageId}
    >
      <header className="artifact-pane-header">
        <div className="artifact-pane-heading">
          <p className="artifact-pane-kicker">{t('artifact.kicker')}</p>
          <h2 className="artifact-pane-title">{title}</h2>
        </div>
        <button
          ref={closeRef}
          type="button"
          className="artifact-pane-close"
          onClick={onClose}
          aria-label={t('artifact.close')}
          title={t('artifact.close')}
        >
          <IconX size={16} />
        </button>
      </header>

      <div className="artifact-pane-body">
        {/* Product surface: the object only — the answer stays in the chat. */}
        <BlockRenderer document={objectDocument} revision={null} widgetSurface="pane" />
      </div>
    </aside>
  );
}
