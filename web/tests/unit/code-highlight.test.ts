import { describe, expect, it } from 'vitest';

import {
  CODE_COLLAPSE_AFTER,
  codeLineCount,
  collapseHighlightedLines,
  hiddenCodeLineCount,
  highlightCode,
  resolveCodeLanguage,
  visibleCodeContent,
} from '../../src/lib/codeHighlight';

describe('codeHighlight', () => {
  it('normalizes fence aliases to sugar-high canonical names', () => {
    expect(resolveCodeLanguage('py')).toBe('python');
    expect(resolveCodeLanguage('ts')).toBe('typescript');
    expect(resolveCodeLanguage('bash')).toBe('shell');
    expect(resolveCodeLanguage('text')).toBe('plaintext');
    expect(resolveCodeLanguage('nope')).toBe('plaintext');
  });

  it('escapes markup so highlight HTML is safe to inject', () => {
    const html = highlightCode('<script>alert(1)</script>', 'html');
    expect(html).not.toContain('<script>');
    expect(html).toContain('&lt;');
    expect(html).toContain('sh__line');
  });

  it('highlights python keywords for agent fences', () => {
    const html = highlightCode('def greet():\n    return 1\n', 'python');
    expect(html).toContain('sh__token--keyword');
    expect(html).toContain('def');
  });

  it('keeps one visual row per source line (no doubled spacing)', () => {
    // Regression 2026-12-08: sugar-high joins line spans with "\n" and the block
    // renderer also paints them as block boxes, so every code line was followed by
    // an empty row inside the pre-wrap <pre>.
    const html = highlightCode('print(1)\n\nprint(2)\n', 'python');
    expect(html).not.toMatch(/<\/span>\n<span class="sh__line">/);
    // One span per source line, including the intentionally empty one and the
    // trailing terminator line.
    expect(html.match(/class="sh__line"/g)).toHaveLength(4);
  });

  it('collapses only the inter-line separator, never token newlines', () => {
    const raw = 'a<span class="sh__line">x</span>\n<span class="sh__line">y</span>';
    expect(collapseHighlightedLines(raw)).toBe(
      'a<span class="sh__line">x</span><span class="sh__line">y</span>'
    );
    expect(collapseHighlightedLines('plain\ntext')).toBe('plain\ntext');
  });

  it('collapses display to the first CODE_COLLAPSE_AFTER lines', () => {
    const lines = Array.from({ length: CODE_COLLAPSE_AFTER + 5 }, (_, i) => `line-${i}`);
    const source = lines.join('\n');
    expect(codeLineCount(source)).toBe(CODE_COLLAPSE_AFTER + 5);
    expect(hiddenCodeLineCount(source)).toBe(5);
    expect(visibleCodeContent(source, false).split('\n')).toHaveLength(CODE_COLLAPSE_AFTER);
    expect(visibleCodeContent(source, true)).toBe(source);
    expect(hiddenCodeLineCount('short\nonly')).toBe(0);
  });
});
