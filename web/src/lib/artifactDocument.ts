/**
 * Artifact-pane rule (ADR 0006; Kimi Work parity).
 *
 * In Kimi the right preview panel opens a *built object* — a widget, dashboard or
 * deliverable card is a pointer to it while the conversation stays in the middle
 * (`kimi.com/code/docs/en/kimi-code-desktop/interface-and-sessions`). The answer
 * body itself is never an artifact: prose, tables, kv, code, lists and charts are
 * answer content and render inline in the transcript.
 *
 * This file used to promote an answer by block mass (dense payload / headings /
 * length). That turned an ordinary structured reply into a second copy of itself
 * in the side pane — the defect recorded in the 20.11 audit (C2). The rule is now
 * object-bound: only a ``WidgetBlock``, the opaque ``kind``/``ref_id`` pointer to
 * an external object (ADR 0006 §2), makes a turn artifact-worthy.
 *
 * ``source_refs`` / ``citations`` are provenance chips and HITL ``actions`` are
 * cards — orthogonal axes, never artifact signals. A declared ``response_shape``
 * stays a ceiling: ``prose`` never opens the pane, because the shape can veto an
 * artifact, never create one.
 */
import type { ContentDocument } from '../types/contentDocument';

/** Blocks that name an object rather than answer text. */
const ARTIFACT_BLOCK_TYPES = new Set<ContentDocument['blocks'][number]['type']>(['widget']);

export function isArtifactWorthy(doc: ContentDocument, responseShape?: string | null): boolean {
  if (doc.blocks.length === 0) return false;

  // C2b: a declared ``prose`` answer is a chat reply however its blocks are composed.
  if (typeof responseShape === 'string' && responseShape.trim() === 'prose') return false;

  return doc.blocks.some(block => ARTIFACT_BLOCK_TYPES.has(block.type));
}
