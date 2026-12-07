import { describe, expect, it } from 'vitest';

import {
  buildPreviewSrcDoc,
  collectWebPreviewBlocks,
  isPreviewableCode,
  PREVIEW_CSP,
  PREVIEW_HEIGHT_MESSAGE,
  PREVIEW_HEIGHT_PROBE,
  PREVIEW_MAX_HEIGHT,
  PREVIEW_MIN_HEIGHT,
  readPreviewHeightMessage,
  sanitizePreviewMarkup,
} from '../../src/lib/codePreview';
import type { CodeBlock, ContentBlock } from '../../src/types/contentDocument';

function code(language: string, content: string, filename?: string): CodeBlock {
  return { type: 'code', language, content, filename: filename ?? null };
}

describe('codePreview', () => {
  it('marks html/css/svg fences as previewable and skips python', () => {
    expect(isPreviewableCode(code('html', '<h1>Hi</h1>'))).toBe(true);
    expect(isPreviewableCode(code('css', 'body { margin: 0; }'))).toBe(true);
    expect(isPreviewableCode(code('python', 'print(1)'))).toBe(false);
  });

  it('keeps inline scripts and on* handlers for interactive Preview (Kimi)', () => {
    const interactive =
      '<html><body>' +
      '<p id="t">hi</p>' +
      '<input type="range" oninput="t.style.fontSize=this.value+\'px\'"/>' +
      '<script>document.getElementById("t").dataset.ready="1"</script>' +
      '</body></html>';
    const clean = sanitizePreviewMarkup(interactive);
    expect(clean.toLowerCase()).toContain('<script');
    expect(clean.toLowerCase()).toContain('oninput');
    expect(clean).toContain('dataset.ready');
    expect(clean).toContain(PREVIEW_CSP);
  });

  it('strips external scripts, modules, frames, and javascript: URLs', () => {
    const dirty =
      '<html><body>' +
      '<script src="https://evil.example/x.js"></script>' +
      '<script type="module">import "x"</script>' +
      '<iframe src="https://evil.example"></iframe>' +
      '<a href="javascript:alert(1)">x</a>' +
      '<p>ok</p>' +
      '</body></html>';
    const clean = sanitizePreviewMarkup(dirty);
    expect(clean.toLowerCase()).not.toContain('evil.example');
    expect(clean.toLowerCase()).not.toContain('type="module"');
    expect(clean.toLowerCase()).not.toContain('<iframe');
    expect(clean.toLowerCase()).not.toContain('javascript:');
    expect(clean).toContain('ok');
    expect(clean).toContain(PREVIEW_CSP);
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
    expect(src).toContain(PREVIEW_CSP);
  });

  it('stitches document-wide CSS and JS into HTML Preview (Kimi multi-file)', () => {
    // Prose between files → each card shows one fence; projectBlocks carries all three.
    const html = code(
      'html',
      '<!DOCTYPE html><html><body>' +
        '<h1 id="dynamicText">Size</h1>' +
        '<input id="fontRange" type="range" min="12" max="48" value="24"/>' +
        '</body></html>',
      'index.html'
    );
    const css = code('css', '#dynamicText { color: navy; }', 'style.css');
    const js = code(
      'javascript',
      "document.getElementById('fontRange').addEventListener('input', (e) => {" +
        " document.getElementById('dynamicText').style.fontSize = e.target.value + 'px';" +
        '});',
      'script.js'
    );
    const src = buildPreviewSrcDoc([html], 0, { projectBlocks: [html, css, js] });
    expect(src).not.toBeNull();
    expect(src).toContain('fontRange');
    expect(src).toContain('#dynamicText { color: navy; }');
    expect(src).toContain("addEventListener('input'");
    expect(src).toContain('fontSize');
    expect(src).toContain(PREVIEW_CSP);
  });

  it('CSS Preview with an HTML sibling shows the stitched page, not sample chrome', () => {
    const html = code('html', '<h1 id="t">Hi</h1>', 'index.html');
    const css = code('css', 'h1 { color: red; }', 'style.css');
    const src = buildPreviewSrcDoc([css], 0, { projectBlocks: [html, css] });
    expect(src).toContain('Hi');
    expect(src).toContain('h1 { color: red; }');
    expect(src).not.toContain('preview-sample');
  });

  it('collectWebPreviewBlocks gathers html/css/js and skips python', () => {
    const blocks: ContentBlock[] = [
      { type: 'heading', level: 2, text: 'HTML', icon: 'document' },
      code('html', '<p>x</p>', 'index.html'),
      { type: 'paragraph', text: 'note' },
      code('css', 'p{}', 'style.css'),
      code('javascript', 'console.log(1)', 'script.js'),
      code('python', 'print(1)', 'main.py'),
    ];
    const web = collectWebPreviewBlocks(blocks);
    expect(web.map(block => block.filename)).toEqual(['index.html', 'style.css', 'script.js']);
  });

  it('preserves slider demo script in full html documents', () => {
    const html = `<!DOCTYPE html>
<html lang="ru">
<head><meta charset="UTF-8"/><title>demo</title></head>
<body>
  <h1 id="label">Изменение размера шрифта</h1>
  <input id="size" type="range" min="12" max="48" value="24"/>
  <p id="sample">Перемещайте ползунок</p>
  <script>
    const size = document.getElementById('size');
    const sample = document.getElementById('sample');
    size.addEventListener('input', () => {
      sample.style.fontSize = size.value + 'px';
    });
  </script>
</body>
</html>`;
    const src = buildPreviewSrcDoc([code('html', html, 'index.html')], 0);
    expect(src).not.toBeNull();
    expect(src).toContain("addEventListener('input'");
    expect(src).toContain('fontSize');
    expect(src).toContain(PREVIEW_CSP);
  });

  it('returns null for non-preview languages', () => {
    expect(buildPreviewSrcDoc([code('python', 'print(1)\n')], 0)).toBeNull();
  });

  it('embeds the height probe once so Preview can grow to full content', () => {
    const src = buildPreviewSrcDoc([code('html', '<h1>Hi</h1>', 'index.html')], 0);
    expect(src).not.toBeNull();
    const probeCount = (src?.match(new RegExp(PREVIEW_HEIGHT_PROBE, 'g')) ?? []).length;
    expect(probeCount).toBe(1);
    expect(src).toContain(PREVIEW_HEIGHT_MESSAGE);

    // Stitching a project must not multiply the probe either.
    const html = code('html', '<h1>Hi</h1>', 'index.html');
    const css = code('css', 'h1 { color: red; }', 'style.css');
    const stitched = buildPreviewSrcDoc([html], 0, { projectBlocks: [html, css] });
    const stitchedCount = (stitched?.match(new RegExp(PREVIEW_HEIGHT_PROBE, 'g')) ?? []).length;
    expect(stitchedCount).toBe(1);
  });

  it('reads only well-formed height messages and clamps them', () => {
    expect(readPreviewHeightMessage({ type: PREVIEW_HEIGHT_MESSAGE, height: 640 })).toBe(640);
    expect(readPreviewHeightMessage({ type: PREVIEW_HEIGHT_MESSAGE, height: 40 })).toBe(
      PREVIEW_MIN_HEIGHT
    );
    expect(readPreviewHeightMessage({ type: PREVIEW_HEIGHT_MESSAGE, height: 99_999 })).toBe(
      PREVIEW_MAX_HEIGHT
    );
    expect(readPreviewHeightMessage({ type: PREVIEW_HEIGHT_MESSAGE, height: '640' })).toBeNull();
    expect(
      readPreviewHeightMessage({ type: PREVIEW_HEIGHT_MESSAGE, height: Number.NaN })
    ).toBeNull();
    expect(readPreviewHeightMessage({ type: 'other', height: 640 })).toBeNull();
    expect(readPreviewHeightMessage(null)).toBeNull();
  });
});
