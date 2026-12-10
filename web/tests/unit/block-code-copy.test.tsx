import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BlockRenderer } from '../../src/components/BlockRenderer';
import { t } from '../../src/i18n';
import { CODE_COLLAPSE_AFTER } from '../../src/lib/codeHighlight';
import { PREVIEW_HEIGHT_MESSAGE } from '../../src/lib/codePreview';
import type { ContentDocument } from '../../src/types/contentDocument';

function docWithCode(language: string, content: string): ContentDocument {
  return {
    schema_version: 1,
    locale: 'ru-RU',
    title: '',
    blocks: [{ type: 'code', language, content }],
    actions: [],
    meta: { confidence: 1, requires_review: false, source_refs: [], interaction: 'none' },
  };
}

describe('BlockRenderer code block — Copy / highlight / collapse (Big Tech 2026)', () => {
  const writeText = vi.fn<() => Promise<void>>();

  beforeEach(() => {
    writeText.mockReset();
    writeText.mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('pins language chrome, highlights, and copies raw content only', async () => {
    const source = 'def greet(name):\n    return f"hi {name}"\n';
    const { container } = render(<BlockRenderer document={docWithCode('python', source)} />);

    expect(container.querySelector('.block-code__lang')?.textContent).toBe('python');
    const pre = container.querySelector('.block-code__pre');
    expect(pre).not.toBeNull();
    expect(pre?.getAttribute('dir')).toBe('ltr');
    expect(pre?.getAttribute('tabindex')).toBe('0');
    expect(pre?.getAttribute('aria-label')).toBe(t('a11y.code', { language: 'python', lines: 3 }));
    expect(container.querySelector('.sh__token--keyword')).not.toBeNull();
    expect(container.querySelector('.block-code__more')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: t('code.copy') }));

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledTimes(1);
      expect(writeText).toHaveBeenCalledWith(source);
    });
    expect(await screen.findByRole('button', { name: t('action.copied') })).toBeInTheDocument();
  });

  it('announces failure when clipboard write rejects', async () => {
    writeText.mockRejectedValueOnce(new Error('denied'));
    render(<BlockRenderer document={docWithCode('css', 'body { margin: 0; }')} />);

    fireEvent.click(screen.getByRole('button', { name: t('code.copy') }));

    expect(await screen.findByRole('button', { name: t('code.copyFailed') })).toBeInTheDocument();
    expect(screen.getByText(t('code.copyFailed'))).toBeInTheDocument();
  });

  it('collapses long fences and still copies the full source', async () => {
    const lines = Array.from({ length: CODE_COLLAPSE_AFTER + 7 }, (_, i) => `print(${i})`);
    const source = lines.join('\n');
    const { container } = render(<BlockRenderer document={docWithCode('python', source)} />);

    const more = screen.getByRole('button', {
      name: t('code.showMore', { count: 7 }),
    });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    expect(container.querySelectorAll('.sh__line')).toHaveLength(CODE_COLLAPSE_AFTER);
    expect(screen.queryByText(`print(${CODE_COLLAPSE_AFTER + 6})`)).not.toBeInTheDocument();

    fireEvent.click(more);
    expect(more).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: t('code.showLess') })).toBeInTheDocument();
    expect(container.querySelectorAll('.sh__line').length).toBeGreaterThan(CODE_COLLAPSE_AFTER);

    fireEvent.click(screen.getByRole('button', { name: t('code.copy') }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(source);
    });
  });

  it('shows filename chrome and tabs consecutive named files', async () => {
    const doc: ContentDocument = {
      schema_version: 1,
      locale: 'ru-RU',
      title: '',
      blocks: [
        { type: 'code', language: 'python', filename: 'a.py', content: 'print("a")\n' },
        { type: 'code', language: 'python', filename: 'b.py', content: 'print("b")\n' },
      ],
      actions: [],
      meta: { confidence: 1, requires_review: false, source_refs: [], interaction: 'none' },
    };
    const { container } = render(<BlockRenderer document={doc} />);

    expect(screen.getByRole('tablist', { name: t('code.files') })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'a.py' })).toHaveAttribute('aria-selected', 'true');
    expect(container.querySelector('.block-code__lang')?.textContent).toBe('a.py');
    expect(container.querySelector('.block-code__lang-sub')?.textContent).toBe('python');

    fireEvent.click(screen.getByRole('tab', { name: 'b.py' }));
    expect(screen.getByRole('tab', { name: 'b.py' })).toHaveAttribute('aria-selected', 'true');
    expect(container.querySelector('.block-code__lang')?.textContent).toBe('b.py');

    fireEvent.click(screen.getByRole('button', { name: t('code.copy') }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('print("b")\n');
    });
  });

  it('opens interactive HTML in Preview immediately with allow-scripts sandbox (Kimi)', () => {
    const doc: ContentDocument = {
      schema_version: 1,
      locale: 'ru-RU',
      title: '',
      blocks: [
        {
          type: 'code',
          language: 'html',
          filename: 'page.html',
          content:
            '<h1 id="t">Hello</h1><script>document.getElementById("t").dataset.live="1"</script>\n',
        },
      ],
      actions: [],
      meta: { confidence: 1, requires_review: false, source_refs: [], interaction: 'none' },
    };
    const { container } = render(<BlockRenderer document={doc} />);

    expect(screen.getByRole('button', { name: t('code.viewPreview') })).toBeInTheDocument();
    const frame = container.querySelector('iframe.block-code__preview');
    expect(frame).not.toBeNull();
    expect(frame?.getAttribute('sandbox')).toBe('allow-scripts');
    expect(frame?.getAttribute('sandbox') ?? '').not.toContain('allow-same-origin');
    const srcDoc = frame?.getAttribute('srcdoc') ?? '';
    expect(srcDoc.toLowerCase()).toContain('<script');
    expect(srcDoc).toContain('dataset.live');
    expect(srcDoc).toContain('Hello');
    expect(container.querySelector('.block-code--preview')).not.toBeNull();

    fireEvent.click(screen.getByRole('button', { name: t('code.viewCode') }));
    expect(container.querySelector('iframe')).toBeNull();
    expect(container.querySelector('.block-code__pre')).not.toBeNull();

    fireEvent.click(screen.getByRole('button', { name: t('code.viewPreview') }));
    expect(container.querySelector('iframe.block-code__preview')).not.toBeNull();
  });

  it('keeps CSS and Python fences in code mode (only web documents auto-preview)', () => {
    const css = render(<BlockRenderer document={docWithCode('css', 'body { margin: 0; }')} />);
    expect(css.container.querySelector('iframe')).toBeNull();

    const py = render(<BlockRenderer document={docWithCode('python', 'print(1)\n')} />);
    expect(py.container.querySelector('iframe')).toBeNull();
    expect(py.container.querySelector('.block-code__pre')).not.toBeNull();
  });

  it('grows the Preview frame to the height it reports (Kimi full display)', async () => {
    const doc: ContentDocument = {
      schema_version: 1,
      locale: 'ru-RU',
      title: '',
      blocks: [{ type: 'code', language: 'html', filename: 'index.html', content: '<h1>Hi</h1>' }],
      actions: [],
      meta: { confidence: 1, requires_review: false, source_refs: [], interaction: 'none' },
    };
    const { container } = render(<BlockRenderer document={doc} />);

    const frame = container.querySelector('iframe.block-code__preview') as HTMLIFrameElement | null;
    expect(frame).not.toBeNull();
    const frameWindow = frame?.contentWindow ?? null;
    expect(frameWindow).not.toBeNull();
    if (!frame || !frameWindow) return;

    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: PREVIEW_HEIGHT_MESSAGE, height: 720 },
        source: frameWindow,
      })
    );

    await waitFor(() => {
      expect(frame.style.height).toBe('720px');
    });
  });
});
