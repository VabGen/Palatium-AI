/**
 * Interactive code Preview for Smart Code Blocks (Kimi / Big Tech 2026).
 *
 * HTML/CSS/SVG paint inside ``sandbox="allow-scripts"`` **without**
 * ``allow-same-origin`` (opaque origin — no parent cookies/DOM). Inline JS and
 * ``on*`` handlers stay so demos (sliders, toggles) work like Kimi widgets.
 *
 * Multi-file answers (``index.html`` + ``style.css`` + ``script.js`` separated by
 * prose, as on kimi.ai) still Preview as one page: the host stitches every web
 * asset from the document into the active HTML (CSS → ``<style>``, JS →
 * ``<script>``). External scripts/modules/frames are stripped; a CSP meta blocks
 * network I/O. Python Run executes server-side behind the same click (ADR 0044).
 */
import { resolveCodeLanguage } from './codeHighlight';
import type { CodeBlock, ContentBlock } from '../types/contentDocument';

export type PreviewKind = 'html' | 'css' | 'svg';

const PREVIEW_LANGS = new Set<string>(['html', 'css', 'svg', 'xml']);
const JS_LANGS = new Set<string>(['javascript', 'js']);

/**
 * Fail-closed CSP for preview ``srcDoc`` — matches the Kimi widget contract:
 * inline script/style only; no fetch/XHR/WebSocket; no frames/objects; no remote
 * assets except ``data:`` / ``blob:`` images and media.
 */
export const PREVIEW_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
  "img-src data: blob:; media-src data: blob:; font-src data:; connect-src 'none'; " +
  "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'";

/** Iframe sandbox tokens — scripts yes, same-origin never (srcdoc escape hatch). */
export const PREVIEW_SANDBOX = 'allow-scripts';

/**
 * Preview height feedback (Kimi "full display"): the frame reports its content height
 * to the host so the card grows with the demo instead of opening a 12rem scroll box.
 * The frame is opaque-origin, so a ``postMessage`` probe is the only channel — and the
 * host must match ``event.source`` before trusting it.
 */
export const PREVIEW_HEIGHT_MESSAGE = 'palatium:preview-height';
export const PREVIEW_HEIGHT_PROBE = 'data-palatium-preview-height';
export const PREVIEW_MIN_HEIGHT = 192;
export const PREVIEW_MAX_HEIGHT = 960;

const HEIGHT_REPORTER =
  `<script ${PREVIEW_HEIGHT_PROBE}>(function(){` +
  'function send(){' +
  'var d=document.documentElement,b=document.body;' +
  'var h=Math.max(d?d.scrollHeight:0,b?b.scrollHeight:0);' +
  `if(h>0){try{parent.postMessage({type:'${PREVIEW_HEIGHT_MESSAGE}',height:h},'*')}catch(e){}}` +
  '}' +
  "window.addEventListener('load',send);" +
  "if(typeof ResizeObserver!=='undefined'){" +
  'try{new ResizeObserver(send).observe(document.documentElement)}catch(e){}' +
  "}else{window.addEventListener('resize',send)}" +
  "if(document.readyState!=='loading'){send()}" +
  '})();</script>';

/** Clamp a frame-reported height; ``null`` means "not a preview height message". */
export function readPreviewHeightMessage(data: unknown): number | null {
  if (typeof data !== 'object' || data === null) return null;
  const record = data as { type?: unknown; height?: unknown };
  if (record.type !== PREVIEW_HEIGHT_MESSAGE) return null;
  const height = record.height;
  if (typeof height !== 'number' || !Number.isFinite(height)) return null;
  return Math.min(PREVIEW_MAX_HEIGHT, Math.max(PREVIEW_MIN_HEIGHT, Math.round(height)));
}

function withHeightReporter(html: string): string {
  if (html.includes(PREVIEW_HEIGHT_PROBE)) return html;
  return /<\/body>/i.test(html)
    ? html.replace(/<\/body>/i, `${HEIGHT_REPORTER}</body>`)
    : `${html}${HEIGHT_REPORTER}`;
}

export function previewKindForLanguage(language: string): PreviewKind | null {
  // sugar-high has no ``svg``/``xml`` LanguageName — check fence aliases first.
  const raw = language.trim().toLowerCase();
  if (raw === 'svg' || raw === 'xml') return 'svg';
  const canonical = resolveCodeLanguage(language);
  if (canonical === 'html') return 'html';
  if (canonical === 'css') return 'css';
  return null;
}

export function isJavascriptCode(block: Pick<CodeBlock, 'language'>): boolean {
  const raw = block.language.trim().toLowerCase();
  if (JS_LANGS.has(raw)) return true;
  return JS_LANGS.has(resolveCodeLanguage(block.language));
}

export function isPreviewableCode(block: Pick<CodeBlock, 'language' | 'content'>): boolean {
  const kind = previewKindForLanguage(block.language);
  if (kind) return true;
  const trimmed = block.content.trim();
  return (
    trimmed.startsWith('<!DOCTYPE') || trimmed.startsWith('<html') || trimmed.startsWith('<svg')
  );
}

/** Code fences that participate in a multi-file HTML Preview stitch (Kimi). */
export function isWebPreviewAsset(block: Pick<CodeBlock, 'language' | 'content'>): boolean {
  return isPreviewableCode(block) || isJavascriptCode(block);
}

export function collectWebPreviewBlocks(blocks: readonly ContentBlock[]): CodeBlock[] {
  return blocks.filter(
    (block): block is CodeBlock => block.type === 'code' && isWebPreviewAsset(block)
  );
}

function isExternalScript(script: Element): boolean {
  if (script.hasAttribute('src')) return true;
  const type = (script.getAttribute('type') ?? '').trim().toLowerCase();
  return type === 'module' || type.includes('importmap');
}

function injectPreviewCsp(doc: Document): void {
  const head = doc.head ?? doc.documentElement;
  doc.querySelectorAll('meta[http-equiv]').forEach(meta => {
    if ((meta.getAttribute('http-equiv') ?? '').toLowerCase() === 'content-security-policy') {
      meta.remove();
    }
  });
  const meta = doc.createElement('meta');
  meta.setAttribute('http-equiv', 'Content-Security-Policy');
  meta.setAttribute('content', PREVIEW_CSP);
  head.insertBefore(meta, head.firstChild);
}

/**
 * Keep inline JS / ``on*`` (interactive Preview). Drop embeds, frames, external
 * scripts/modules, ``javascript:`` URLs, and ``<base>`` (navigation escape).
 */
export function sanitizePreviewMarkup(html: string): string {
  if (typeof DOMParser === 'undefined') {
    // SSR / non-DOM path: keep inline script bodies; drop src= and modules roughly.
    const withoutExternal = html
      .replace(/<script\b[^>]*\bsrc\s*=[^>]*>[\s\S]*?<\/script>/gi, '')
      .replace(/<script\b[^>]*\btype\s*=\s*(['"])module\1[^>]*>[\s\S]*?<\/script>/gi, '')
      .replace(/<(iframe|object|embed|base)\b[^>]*>[\s\S]*?(?:<\/\1>)?/gi, '')
      .replace(/\shref\s*=\s*(['"])\s*javascript:[^'"]*\1/gi, '');
    if (/<head\b/i.test(withoutExternal)) {
      return withHeightReporter(
        withoutExternal.replace(
          /<head\b([^>]*)>/i,
          `<head$1><meta http-equiv="Content-Security-Policy" content="${PREVIEW_CSP}"/>`
        )
      );
    }
    return withHeightReporter(
      `<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="${PREVIEW_CSP}"/></head><body>${withoutExternal}</body></html>`
    );
  }
  const doc = new DOMParser().parseFromString(html, 'text/html');
  doc.querySelectorAll('iframe,object,embed,base,link[rel="import"]').forEach(node => {
    node.remove();
  });
  doc.querySelectorAll('script').forEach(script => {
    if (isExternalScript(script)) script.remove();
  });
  doc.querySelectorAll('*').forEach(element => {
    for (const attr of [...element.attributes]) {
      const value = attr.value.trim().toLowerCase();
      if (value.startsWith('javascript:')) {
        element.removeAttribute(attr.name);
      }
    }
  });
  injectPreviewCsp(doc);
  return withHeightReporter(`<!DOCTYPE html>${doc.documentElement.outerHTML}`);
}

function appendProjectAssets(
  html: string,
  styles: readonly string[],
  scripts: readonly string[]
): string {
  if (styles.length === 0 && scripts.length === 0) {
    return sanitizePreviewMarkup(html);
  }
  if (typeof DOMParser === 'undefined') {
    const styleTag = styles.length > 0 ? `<style>\n${styles.join('\n')}\n</style>` : '';
    const scriptTag = scripts.map(body => `<script>\n${body}\n</script>`).join('\n');
    let merged = sanitizePreviewMarkup(html);
    if (styleTag) {
      merged = /<\/head>/i.test(merged)
        ? merged.replace(/<\/head>/i, `${styleTag}</head>`)
        : `${styleTag}${merged}`;
    }
    if (scriptTag) {
      merged = /<\/body>/i.test(merged)
        ? merged.replace(/<\/body>/i, `${scriptTag}</body>`)
        : `${merged}${scriptTag}`;
    }
    return merged;
  }
  const doc = new DOMParser().parseFromString(sanitizePreviewMarkup(html), 'text/html');
  for (const css of styles) {
    const style = doc.createElement('style');
    style.textContent = css;
    (doc.head ?? doc.documentElement).appendChild(style);
  }
  for (const js of scripts) {
    const script = doc.createElement('script');
    script.textContent = js;
    (doc.body ?? doc.documentElement).appendChild(script);
  }
  injectPreviewCsp(doc);
  return withHeightReporter(`<!DOCTYPE html>${doc.documentElement.outerHTML}`);
}

function wrapDocument(
  bodyInner: string,
  styles: readonly string[],
  scripts: readonly string[] = []
): string {
  const styleTag = styles.length > 0 ? `<style>\n${styles.join('\n')}\n</style>` : '';
  const scriptTag = scripts.map(body => `<script>\n${body}\n</script>`).join('\n');
  return sanitizePreviewMarkup(`<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
${styleTag}
</head>
<body>
${bodyInner}
${scriptTag}
</body>
</html>`);
}

function looksLikeFullHtml(content: string): boolean {
  const head = content.trimStart().slice(0, 64).toLowerCase();
  return head.startsWith('<!doctype') || head.startsWith('<html');
}

function projectStyles(project: readonly CodeBlock[]): string[] {
  return project
    .filter(block => previewKindForLanguage(block.language) === 'css')
    .map(block => block.content);
}

function projectScripts(project: readonly CodeBlock[]): string[] {
  return project.filter(block => isJavascriptCode(block)).map(block => block.content);
}

function projectHtmlBase(project: readonly CodeBlock[]): CodeBlock | null {
  for (const block of project) {
    if (previewKindForLanguage(block.language) === 'html') return block;
  }
  for (const block of project) {
    if (looksLikeFullHtml(block.content) || block.content.trim().startsWith('<')) {
      if (!isJavascriptCode(block) && previewKindForLanguage(block.language) !== 'css') {
        return block;
      }
    }
  }
  return null;
}

export type BuildPreviewOptions = {
  /** Document-wide web fences (HTML/CSS/JS) — may outspan the active tab group. */
  projectBlocks?: readonly CodeBlock[];
};

/**
 * Build a Preview ``srcDoc``. Sibling / document ``css`` + ``javascript`` fences
 * are injected so multi-file answers Preview like kimi.ai (one working page).
 */
export function buildPreviewSrcDoc(
  blocks: readonly CodeBlock[],
  activeIndex: number,
  options?: BuildPreviewOptions
): string | null {
  const active = blocks[activeIndex];
  if (!active || !isPreviewableCode(active)) return null;

  const project = options?.projectBlocks?.length ? options.projectBlocks : blocks;
  const kind =
    previewKindForLanguage(active.language) ??
    (active.content.trim().startsWith('<svg') ? 'svg' : 'html');
  const styles = projectStyles(project);
  const scripts = projectScripts(project);
  const htmlBase = projectHtmlBase(project);

  // CSS (or SVG) Preview with an HTML sibling → full page stitch, not sample chrome.
  if ((kind === 'css' || kind === 'svg') && htmlBase && htmlBase !== active) {
    if (looksLikeFullHtml(htmlBase.content)) {
      return appendProjectAssets(htmlBase.content, styles, scripts);
    }
    return wrapDocument(htmlBase.content, styles, scripts);
  }

  if (kind === 'css') {
    return wrapDocument(
      `<main class="preview-sample">
  <h1>Heading</h1>
  <p>Sample paragraph for stylesheet preview.</p>
  <button type="button">Button</button>
</main>`,
      [active.content],
      scripts
    );
  }

  if (kind === 'svg') {
    const svg = active.content.trim().startsWith('<svg')
      ? active.content
      : `<svg xmlns="http://www.w3.org/2000/svg">${active.content}</svg>`;
    return wrapDocument(svg, styles, scripts);
  }

  if (looksLikeFullHtml(active.content)) {
    return appendProjectAssets(active.content, styles, scripts);
  }

  return wrapDocument(active.content, styles, scripts);
}

export function canPreviewBlocks(
  blocks: readonly CodeBlock[],
  activeIndex: number,
  options?: BuildPreviewOptions
): boolean {
  return buildPreviewSrcDoc(blocks, activeIndex, options) !== null;
}

/** Languages that participate in the Preview gate (tests / diagnostics). */
export function previewableLanguageSet(): ReadonlySet<string> {
  return PREVIEW_LANGS;
}
