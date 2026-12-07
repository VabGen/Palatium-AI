import { memo, useMemo } from 'react';
import type { Components } from 'react-markdown';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { normalizeInlineMarkdown } from '../lib/markdown';

export type CiteClickHandler = (n: number, label: string) => void;

type Props = {
  text: string;
  /** Filenames for ``[n]`` chips; index 0 = cite ``[1]``. Absent → markers stay plain. */
  sourceRefs?: readonly string[];
  /**
   * Kimi-style: open the source (file preview / citation panel). Never hash-scroll —
   * ``href="#source-ref-n"`` jumped the chat and broke layout (live 2026-12-01).
   */
  onCiteClick?: CiteClickHandler;
};

/**
 * Inline GFM subset for ContentDocument string fields.
 * Formatter streams ``**bold**`` / ``*italic*``; BlockRenderer must not show markers.
 * Block constructs (tables, lists, headings) are disallowed — structure already
 * lives in typed blocks; cells stay inline-only.
 *
 * Resolvable ``[n]`` become cite chips (grounding) when ``sourceRefs`` is set.
 * Click opens the source rail — same job as the footer source chip (Kimi dual-pane).
 */
const inlineComponents: Components = {
  p: ({ children }) => <>{children}</>,
  a: ({ children }) => <span>{children}</span>,
  img: () => null,
};

const ALLOWED = ['p', 'strong', 'em', 'del', 'code', 'a', 'br'] as const;
const CITE_RE = /\[(\d{1,2})\](?!\()/g;

type Segment =
  | { kind: 'text'; value: string; start: number }
  | { kind: 'cite'; n: number; label: string; start: number };

function splitCites(text: string, sourceRefs: readonly string[]): Segment[] {
  if (!text || sourceRefs.length === 0) {
    return text ? [{ kind: 'text', value: text, start: 0 }] : [];
  }
  const parts: Segment[] = [];
  let last = 0;
  for (const match of text.matchAll(CITE_RE)) {
    const n = Number(match[1]);
    const index = match.index ?? 0;
    if (index > last) {
      parts.push({ kind: 'text', value: text.slice(last, index), start: last });
    }
    if (n >= 1 && n <= sourceRefs.length) {
      parts.push({
        kind: 'cite',
        n,
        label: sourceRefs[n - 1] ?? String(n),
        start: index,
      });
    } else {
      parts.push({ kind: 'text', value: match[0], start: index });
    }
    last = index + match[0].length;
  }
  if (last < text.length) {
    parts.push({ kind: 'text', value: text.slice(last), start: last });
  }
  return parts;
}

const MarkdownBit = memo(function MarkdownBit({ text }: { text: string }) {
  if (!text) return null;
  // Table/kv cells from the model often arrive as ``**Скан 1`` / ``** text`` —
  // illegal CommonMark that would paint the markers. Normalize before parse.
  const prepared = normalizeInlineMarkdown(text);
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      allowedElements={[...ALLOWED]}
      unwrapDisallowed
      components={inlineComponents}
    >
      {prepared}
    </ReactMarkdown>
  );
});

/**
 * Текст без чипов: `[n]`, которые стали бы чипом, в подписи-атрибуте не нужны.
 *
 * Использует тот же разбор, что и рендер, поэтому подпись не может разойтись с телом
 * (второй regex дал бы второй ответ на вопрос «какие `[n]` резолвятся»).
 */
export function stripResolvableCites(text: string, sourceRefs: readonly string[]): string {
  if (!text || sourceRefs.length === 0) return text;
  return splitCites(text, sourceRefs)
    .map(segment => (segment.kind === 'text' ? segment.value : ''))
    .join('');
}

/** Short label for a11y — basename without underscore noise from storage names. */
function citeAriaLabel(n: number, label: string): string {
  const clean = label.replace(/_/g, ' ').trim() || String(n);
  return `${n}: ${clean}`;
}

export const InlineMarkdown = memo(function InlineMarkdown({
  text,
  sourceRefs = [],
  onCiteClick,
}: Props) {
  const segments = useMemo(() => splitCites(text, sourceRefs), [text, sourceRefs]);
  if (!text) return null;
  if (sourceRefs.length === 0) {
    return <MarkdownBit text={text} />;
  }
  return (
    <>
      {segments.map(segment => {
        if (segment.kind === 'text') {
          return <MarkdownBit key={`t-${segment.start}`} text={segment.value} />;
        }
        return (
          <button
            key={`c-${segment.start}-${segment.n}`}
            type="button"
            className="cite-marker"
            aria-label={citeAriaLabel(segment.n, segment.label)}
            onClick={() => onCiteClick?.(segment.n, segment.label)}
          >
            {segment.n}
          </button>
        );
      })}
    </>
  );
});
