/**
 * Static code Preview for Smart Code Blocks (Big Tech 2026 / ChatGPT Code|Preview).
 *
 * Run / script execution stays deferred: coder has no sandbox tools (020). This
 * path only paints HTML/CSS/SVG inside an empty ``sandbox`` iframe (no
 * ``allow-scripts``), after stripping script/handlers/embeds. That is display,
 * not code-exec HITL.
 */
import { resolveCodeLanguage } from './codeHighlight';
import type { CodeBlock } from '../types/contentDocument';

export type PreviewKind = 'html' | 'css' | 'svg';

const PREVIEW_LANGS = new Set<string>(['html', 'css', 'svg', 'xml']);

export function previewKindForLanguage(language: string): PreviewKind | null {
  const canonical = resolveCodeLanguage(language);
  if (canonical === 'html') return 'html';
  if (canonical === 'css') return 'css';
  if (canonical === 'svg' || canonical === 'xml') return 'svg';
  return null;
}

export function isPreviewableCode(block: Pick<CodeBlock, 'language' | 'content'>): boolean {
  const kind = previewKindForLanguage(block.language);
  if (kind) return true;
  const trimmed = block.content.trim();
  return (
    trimmed.startsWith('<!DOCTYPE') || trimmed.startsWith('<html') || trimmed.startsWith('<svg')
  );
}

/** Strip executable surfaces before ``srcDoc`` (fail-closed; scripts never run anyway). */
export function sanitizePreviewMarkup(html: string): string {
  if (typeof DOMParser === 'undefined') {
    return html
      .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
      .replace(/\son[a-z]+\s*=\s*(['"]).*?\1/gi, '')
      .replace(/\shref\s*=\s*(['"])\s*javascript:[^'"]*\1/gi, '');
  }
  const doc = new DOMParser().parseFromString(html, 'text/html');
  doc.querySelectorAll('script,iframe,object,embed,link[rel="import"]').forEach(node => {
    node.remove();
  });
  doc.querySelectorAll('*').forEach(element => {
    for (const attr of [...element.attributes]) {
      const name = attr.name.toLowerCase();
      const value = attr.value.trim().toLowerCase();
      if (name.startsWith('on') || value.startsWith('javascript:')) {
        element.removeAttribute(attr.name);
      }
    }
  });
  return `<!DOCTYPE html>${doc.documentElement.outerHTML}`;
}

function wrapDocument(bodyInner: string, styles: readonly string[]): string {
  const styleTag = styles.length > 0 ? `<style>\n${styles.join('\n')}\n</style>` : '';
  return sanitizePreviewMarkup(`<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
${styleTag}
</head>
<body>
${bodyInner}
</body>
</html>`);
}

function looksLikeFullHtml(content: string): boolean {
  const head = content.trimStart().slice(0, 64).toLowerCase();
  return head.startsWith('<!doctype') || head.startsWith('<html');
}

/**
 * Build a static ``srcDoc`` for the active fence. Sibling ``css`` fences in the
 * same tab group are injected so multi-file HTML+CSS previews match ChatGPT.
 */
export function buildPreviewSrcDoc(
  blocks: readonly CodeBlock[],
  activeIndex: number
): string | null {
  const active = blocks[activeIndex];
  if (!active || !isPreviewableCode(active)) return null;

  const kind =
    previewKindForLanguage(active.language) ??
    (active.content.trim().startsWith('<svg') ? 'svg' : 'html');
  const cssSiblings = blocks
    .filter(block => previewKindForLanguage(block.language) === 'css')
    .map(block => block.content);

  if (kind === 'css') {
    // Neutral sample chrome so selectors like ``h1`` / ``button`` have something to paint.
    return wrapDocument(
      `<main class="preview-sample">
  <h1>Heading</h1>
  <p>Sample paragraph for stylesheet preview.</p>
  <button type="button">Button</button>
</main>`,
      [active.content]
    );
  }

  if (kind === 'svg') {
    const svg = active.content.trim().startsWith('<svg')
      ? active.content
      : `<svg xmlns="http://www.w3.org/2000/svg">${active.content}</svg>`;
    return wrapDocument(svg, cssSiblings);
  }

  if (looksLikeFullHtml(active.content)) {
    // Full document: still strip scripts; inject sibling CSS into <head> when present.
    let html = sanitizePreviewMarkup(active.content);
    if (cssSiblings.length > 0 && typeof DOMParser !== 'undefined') {
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const style = doc.createElement('style');
      style.textContent = cssSiblings.join('\n');
      (doc.head ?? doc.documentElement).appendChild(style);
      html = `<!DOCTYPE html>${doc.documentElement.outerHTML}`;
    }
    return html;
  }

  return wrapDocument(active.content, cssSiblings);
}

export function canPreviewBlocks(blocks: readonly CodeBlock[], activeIndex: number): boolean {
  return buildPreviewSrcDoc(blocks, activeIndex) !== null;
}

/** Languages that participate in the Preview gate (tests / diagnostics). */
export function previewableLanguageSet(): ReadonlySet<string> {
  return PREVIEW_LANGS;
}
