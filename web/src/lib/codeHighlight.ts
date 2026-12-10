/**
 * Runtime code highlighting for Smart Code Blocks.
 *
 * Shiki (~200 KiB) is the fidelity gold standard, but the embed widget is a
 * single-file IIFE (`vite.config.wc.ts` → `codeSplitting: false`) under a
 * 224 KiB gzip budget (084). sugar-high (~5 KiB, agent-oriented, CSS-var
 * theming) is the 2026 runtime default for that constraint; unknown fences
 * fall back to ``plaintext`` so HTML is always escaped.
 */
import { highlight, type LanguageName } from 'sugar-high';
import { lang as normalizeLang } from 'sugar-high/lang';

/** chatcn / Big Tech default: collapse behind «Show N more» past this many lines. */
export const CODE_COLLAPSE_AFTER = 24;

export function codeLineCount(content: string): number {
  return content.length === 0 ? 0 : content.split('\n').length;
}

/** Visible source when a long block is collapsed (full ``content`` still copied). */
export function visibleCodeContent(content: string, expanded: boolean): string {
  if (expanded) return content;
  const lines = content.split('\n');
  if (lines.length <= CODE_COLLAPSE_AFTER) return content;
  return lines.slice(0, CODE_COLLAPSE_AFTER).join('\n');
}

export function hiddenCodeLineCount(content: string): number {
  const total = codeLineCount(content);
  return total > CODE_COLLAPSE_AFTER ? total - CODE_COLLAPSE_AFTER : 0;
}

export function resolveCodeLanguage(language: string): LanguageName {
  return normalizeLang(language.trim()) ?? 'plaintext';
}

/** Escaped highlighted HTML; never throws — plaintext on any failure. */
export function highlightCode(code: string, language: string): string {
  const canonical = resolveCodeLanguage(language);
  try {
    return collapseHighlightedLines(highlight(code, { lang: canonical }));
  } catch {
    return collapseHighlightedLines(highlight(code, { lang: 'plaintext' }));
  }
}

/**
 * sugar-high returns one ``<span class="sh__line">`` per source line joined by a
 * literal ``\n``. The code block renders those spans as blocks (``display: block``
 * keeps empty lines measurable), so inside a ``pre-wrap`` <pre> the joining newline
 * renders *as well* and every code line gains an empty line under it. Drop the
 * separator; the block boxes are the line breaks. Empty source lines stay as empty
 * ``sh__line`` spans, so ``3 + 3`` keeps its blank rows.
 */
export function collapseHighlightedLines(html: string): string {
  return html.replace(/<\/span>\n<span class="sh__line">/g, '</span><span class="sh__line">');
}
