import { describe, expect, it } from 'vitest';

import {
  buildPreviewSrcDoc,
  isPreviewableCode,
  sanitizePreviewMarkup,
} from '../../src/lib/codePreview';
import type { CodeBlock } from '../../src/types/contentDocument';

function code(language: string, content: string, filename?: string): CodeBlock {
  return { type: 'code', language, content, filename: filename ?? null };
}

describe('codePreview', () => {
  it('marks html/css/svg fences as previewable and skips python', () => {
    expect(isPreviewableCode(code('html', '<h1>Hi</h1>'))).toBe(true);
    expect(isPreviewableCode(code('css', 'body { margin: 0; }'))).toBe(true);
    expect(isPreviewableCode(code('python', 'print(1)'))).toBe(false);
  });

  it('strips scripts and event handlers before srcDoc', () => {
    const dirty =
      '<html><body><img src=x onerror="alert(1)"/><script>alert(2)</script><p>ok</p></body></html>';
    const clean = sanitizePreviewMarkup(dirty);
    expect(clean.toLowerCase()).not.toContain('<script');
    expect(clean.toLowerCase()).not.toContain('onerror');
    expect(clean).toContain('ok');
  });

  it('builds html preview and injects sibling css from the tab group', () => {
    const blocks = [
      code('html', '<h1 class="title">Hello</h1>', 'index.html'),
      code('css', '.title { color: tomato; }', 'styles.css'),
    ];
    const src = buildPreviewSrcDoc(blocks, 0);
    expect(src).not.toBeNull();
    expect(src).toContain('Hello');
    expect(src).toContain('.title { color: tomato; }');
    expect(src?.toLowerCase()).not.toContain('<script');
  });

  it('returns null for non-preview languages', () => {
    expect(buildPreviewSrcDoc([code('python', 'print(1)\n')], 0)).toBeNull();
  });
});
