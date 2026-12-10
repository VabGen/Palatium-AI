import {
  memo,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { TokenIcon } from '../icons/TokenIcon';
import { KimiActionIcon } from '../icons/kimiActionIcons';
import { IconCheck, IconLightbulb } from '../icons/kimiStroke';
import { iconForStepStatus, iconForTone } from '../icons/semanticIcons';
import { InlineMarkdown, stripResolvableCites, type CiteClickHandler } from './InlineMarkdown';
import { IconButton } from './ui/IconButton';
import { WidgetEmbed } from './WidgetEmbed';
import { t } from '../i18n';
import {
  codeLineCount,
  hiddenCodeLineCount,
  highlightCode,
  visibleCodeContent,
} from '../lib/codeHighlight';
import {
  buildPreviewSrcDoc,
  collectWebPreviewBlocks,
  previewKindForLanguage,
  PREVIEW_SANDBOX,
  readPreviewHeightMessage,
} from '../lib/codePreview';
import { isRecommendationChrome } from '../lib/recommendations';
import { changedBlockIndices } from '../lib/revision';
import { plainInline } from '../lib/streamA11y';
import type {
  CalloutBlock,
  ChartBlock,
  CodeBlock,
  ContentBlock,
  ContentDocument,
  DocumentRevision,
  FormulaBlock,
  HeadingBlock,
  KeyValueBlock,
  ListBlock,
  ParagraphBlock,
  StepsBlock,
  TableBlock,
  WidgetBlock,
} from '../types/contentDocument';

type BlockRendererProps = {
  document: ContentDocument;
  /**
   * Diff против предыдущего ответа (W7b). Индексы изменённых блоков приходят с
   * сервера — см. `DocumentRevision.changed_block_indices`.
   */
  revision?: DocumentRevision | null;
  /**
   * Kimi dual-pane: inline ``[n]`` opens the cited file / citation panel.
   * Must not hash-scroll — that jumped the chat layout (live 2026-12-01).
   */
  onCiteClick?: CiteClickHandler;
  /** ADR 0044: the Run click is the consent — the host executes, no second card. */
  onPythonRun?: (sourceText: string) => void | Promise<void>;
  /**
   * Где рисуется `WidgetBlock`: в ленте это указатель (`inline`), в правой
   * панели — сам объект (`pane`, ADR 0006 §2).
   */
  widgetSurface?: 'inline' | 'pane';
};

function isPythonLanguage(language: string): boolean {
  const normalized = language.trim().toLowerCase();
  return normalized === 'python' || normalized === 'py';
}

/**
 * Long answers: render every section inline — kimi.ai never folds answer H2s
 * into bordered boxes (live `/chat` shows all headings in flow).
 * Exception: heading with IconToken ``check`` + body → cream tip card
 * (typed chrome, not title phrase match — 055 / OpenAI·Anthropic·Kimi 2026).
 */

type DocSegment =
  | { kind: 'single'; index: number }
  | { kind: 'code_tabs'; indices: readonly number[] }
  | { kind: 'recommendations'; headingIndex: number; bodyIndices: readonly number[] };

function namedCodeFilename(block: ContentBlock | undefined): string | null {
  if (!block || block.type !== 'code') return null;
  const name = block.filename?.trim();
  return name ? name : null;
}

function segmentDocumentBlocks(blocks: readonly ContentBlock[]): DocSegment[] {
  const segments: DocSegment[] = [];
  let index = 0;
  while (index < blocks.length) {
    const block = blocks[index];
    if (block?.type === 'heading' && isRecommendationChrome(block.icon)) {
      const headingIndex = index;
      const bodyIndices: number[] = [];
      index += 1;
      while (index < blocks.length && blocks[index]?.type !== 'heading') {
        bodyIndices.push(index);
        index += 1;
      }
      segments.push({ kind: 'recommendations', headingIndex, bodyIndices });
      continue;
    }
    // Consecutive named files → one tabbed Smart Code Block (Cursor / chatcn 2026).
    if (namedCodeFilename(block)) {
      const indices: number[] = [index];
      index += 1;
      while (namedCodeFilename(blocks[index])) {
        indices.push(index);
        index += 1;
      }
      if (indices.length >= 2) {
        segments.push({ kind: 'code_tabs', indices });
        continue;
      }
      segments.push({ kind: 'single', index: indices[0]! });
      continue;
    }
    segments.push({ kind: 'single', index });
    index += 1;
  }
  return segments;
}

export const BlockRenderer = memo(
  ({ document, revision, onCiteClick, onPythonRun, widgetSurface }: BlockRendererProps) => {
    const changed = useMemo(() => changedBlockIndices(revision), [revision]);
    const sourceRefs = document.meta.source_refs ?? [];
    const segments = useMemo(() => segmentDocumentBlocks(document.blocks), [document.blocks]);
    // Kimi multi-file: HTML/CSS/JS may sit in separate cards with prose between —
    // Preview still stitches every web fence from the answer into one page.
    const webProjectBlocks = useMemo(
      () => collectWebPreviewBlocks(document.blocks),
      [document.blocks]
    );

    const wrapChanged = (index: number, node: ReactNode) => {
      if (!changed.has(index)) return node;
      return (
        <div className="doc-block-changed" data-revision="changed">
          <span className="sr-only">{t('revision.changedBlock')}</span>
          {node}
        </div>
      );
    };

    return (
      <article className="doc" lang={document.locale}>
        {document.title && (
          <header className="doc-title">
            <InlineMarkdown text={document.title} />
          </header>
        )}
        <div className="doc-blocks">
          {segments.map(segment => {
            if (segment.kind === 'single') {
              const block = document.blocks[segment.index];
              if (!block) return null;
              return (
                <div key={`${block.type}-${segment.index}`}>
                  {wrapChanged(
                    segment.index,
                    <BlockView
                      block={block}
                      sourceRefs={sourceRefs}
                      onCiteClick={onCiteClick}
                      webProjectBlocks={webProjectBlocks}
                      onPythonRun={onPythonRun}
                      widgetSurface={widgetSurface}
                    />
                  )}
                </div>
              );
            }
            if (segment.kind === 'code_tabs') {
              const codeBlocks = segment.indices
                .map(i => document.blocks[i])
                .filter((b): b is CodeBlock => b?.type === 'code');
              if (codeBlocks.length === 0) return null;
              const node = (
                <CodeView
                  blocks={codeBlocks}
                  projectBlocks={webProjectBlocks}
                  onPythonRun={onPythonRun}
                />
              );
              const changedHere = segment.indices.some(i => changed.has(i));
              return (
                <div key={`code-tabs-${segment.indices[0]}`}>
                  {changedHere ? wrapChanged(segment.indices[0]!, node) : node}
                </div>
              );
            }
            const body = segment.bodyIndices.map(bodyIndex => {
              const block = document.blocks[bodyIndex];
              if (!block) return null;
              return (
                <div key={`${block.type}-${bodyIndex}`}>
                  {wrapChanged(
                    bodyIndex,
                    <BlockView
                      block={block}
                      sourceRefs={sourceRefs}
                      onCiteClick={onCiteClick}
                      webProjectBlocks={webProjectBlocks}
                      onPythonRun={onPythonRun}
                      widgetSurface={widgetSurface}
                    />
                  )}
                </div>
              );
            });
            return (
              <RecommendationsCard key={`rec-${segment.headingIndex}`}>{body}</RecommendationsCard>
            );
          })}
        </div>
      </article>
    );
  }
);

function RecommendationsCard({ children }: { children: ReactNode }) {
  return (
    <aside className="block-recommendations" aria-label={t('doc.recommendations')}>
      <header className="block-recommendations__header">
        <IconLightbulb size={18} aria-hidden className="block-recommendations__icon" />
        <span className="block-recommendations__title">{t('doc.recommendations')}</span>
      </header>
      <div className="block-recommendations__body">{children}</div>
    </aside>
  );
}

type WithSources = {
  sourceRefs: readonly string[];
  onCiteClick?: CiteClickHandler;
  webProjectBlocks?: readonly CodeBlock[];
  onPythonRun?: (sourceText: string) => void | Promise<void>;
  /** `pane` — правая панель рисует объект, а не карточку-указатель из ленты. */
  widgetSurface?: 'inline' | 'pane';
};

const BlockView = memo(
  ({
    block,
    sourceRefs,
    onCiteClick,
    webProjectBlocks,
    onPythonRun,
    widgetSurface,
  }: { block: ContentBlock } & WithSources) => {
    switch (block.type) {
      case 'heading':
        return <HeadingView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'paragraph':
        return <ParagraphView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'list':
        return <ListView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'table':
        return <TableView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'callout':
        return <CalloutView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'code':
        return (
          <CodeView blocks={[block]} projectBlocks={webProjectBlocks} onPythonRun={onPythonRun} />
        );
      case 'formula':
        return <FormulaView block={block} />;
      case 'kv':
        return <KeyValueView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'steps':
        return <StepsView block={block} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />;
      case 'chart':
        return <ChartView block={block} />;
      case 'divider':
        return <hr className="block-divider" />;
      case 'widget':
        return <WidgetView block={block} surface={widgetSurface} />;
      default:
        return null;
    }
  }
);

// ---- Вьюхи с мемоизацией ----
const HeadingView = memo(
  ({ block, sourceRefs, onCiteClick }: { block: HeadingBlock } & WithSources) => {
    const Tag = `h${block.level}` as 'h1' | 'h2' | 'h3';
    return (
      <Tag className={`block-heading level-${block.level}`}>
        <TokenIcon token={block.icon} size={block.level === 1 ? 22 : 18} />
        <span>
          <InlineMarkdown text={block.text} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
        </span>
      </Tag>
    );
  }
);

const ParagraphView = memo(
  ({ block, sourceRefs, onCiteClick }: { block: ParagraphBlock } & WithSources) => (
    <p className="block-paragraph">
      <TokenIcon token={block.icon} size={16} />
      <span>
        <InlineMarkdown text={block.text} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
      </span>
    </p>
  )
);

/** Legacy text marker before ``ListItem.level`` existed (server still strips it). */
const NESTED_ITEM_PREFIX = '· ';

function listItemPresentation(item: ListBlock['items'][number]): {
  text: string;
  level: number;
} {
  let text = item.text;
  let level = typeof item.level === 'number' && item.level > 0 ? Math.min(item.level, 2) : 0;
  while (text.startsWith(NESTED_ITEM_PREFIX)) {
    text = text.slice(NESTED_ITEM_PREFIX.length);
    level = Math.max(level, 1);
  }
  return { text, level };
}

/**
 * Collapse 「Title — Title」 when the model copied ``emphasis`` into ``text``.
 * Mirror of ``kvDisplayParts`` for list chrome — exact duplicate only; a longer
 * body that merely starts with the title stays ``Title — full sentence``.
 */
function listItemDisplayParts(
  emphasis: string | null | undefined,
  text: string
): { lead: string | null; body: string | null } {
  const lead = (emphasis ?? '').trim();
  const body = text.trim();
  if (!lead) return { lead: null, body: body || null };
  if (!body || body.toLocaleLowerCase() === lead.toLocaleLowerCase()) {
    return { lead, body: null };
  }
  return { lead, body };
}

const ListView = memo(({ block, sourceRefs, onCiteClick }: { block: ListBlock } & WithSources) => {
  const Tag = block.style === 'ordered' ? 'ol' : 'ul';
  return (
    <Tag className={`block-list style-${block.style}`}>
      {block.items.map((item, i) => {
        const { text, level } = listItemPresentation(item);
        const { lead, body } = listItemDisplayParts(item.emphasis, text);
        const nestedClass = level > 0 ? ` nested level-${level}` : '';
        const hasIcon = Boolean(item.icon);
        return (
          <li
            key={i}
            className={`block-list-item${nestedClass}${hasIcon ? ' has-token-icon' : ''}`}
          >
            {hasIcon ? <TokenIcon token={item.icon} size={16} /> : null}
            <span>
              {lead ? <strong>{lead}</strong> : null}
              {lead && body ? ' — ' : null}
              {body ? (
                <InlineMarkdown text={body} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
              ) : null}
            </span>
          </li>
        );
      })}
    </Tag>
  );
});

// A row that cannot finish on a phone becomes a card (see ``TableView``). The number is
// the same floor the server lint ``table_too_wide`` measures
// (``domain/content/lint/rules.py::_MAX_TABLE_COLUMNS``): five columns need ~620px at
// ``min-width: 6rem`` per cell, against a 390px viewport. Two places, one number —
// ``tests/unit/test_content_lint.py`` fails if they drift.
const WIDE_TABLE_COLUMNS = 4;

const TableView = memo(
  ({ block, sourceRefs, onCiteClick }: { block: TableBlock } & WithSources) => {
    // Cards are a layout decision, not a content change: the table stays the same table,
    // only the mobile presentation stacks it. Threshold is column count, not text length —
    // a table with fewer columns still reads fine and keeps its grid.
    const stacked = block.columns.length > WIDE_TABLE_COLUMNS;
    return (
      <div className={stacked ? 'block-table-wrap block-table-wrap--stacked' : 'block-table-wrap'}>
        <table className="block-table">
          <thead>
            <tr>
              {block.columns.map((col, ci) => (
                // Index keys: two columns may legitimately share a label, and a duplicate
                // key made React reuse the wrong header cell.
                <th key={ci} scope="col">
                  <InlineMarkdown text={col} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {block.rows.map((row, ri) => (
              <tr key={ri}>
                {row.map((cell, ci) => (
                  <td key={ci} data-label={cellLabel(block.columns[ci], sourceRefs)}>
                    {/* Own box for the value: on a phone the cell is a two-column row
                      (label + value), and a bare `<td>` as flex container would split
                      inline markdown — `**bold**` or a cite chip would become a separate
                      flex item with its own gap. */}
                    <span className="block-table__value">
                      <InlineMarkdown
                        text={cell}
                        sourceRefs={sourceRefs}
                        onCiteClick={onCiteClick}
                      />
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
);

/**
 * Plain column name for the stacked card label.
 *
 * The value sits alone in its own row once the grid collapses, so it needs the name
 * next to it; markdown and cite chips stay in the body, not in the attribute.
 */
function cellLabel(column: string | undefined, sourceRefs: readonly string[]): string {
  if (!column) return '';
  return plainInline(stripResolvableCites(column, sourceRefs));
}

const CalloutView = memo(
  ({ block, sourceRefs, onCiteClick }: { block: CalloutBlock } & WithSources) => {
    if (isRecommendationChrome(block.icon)) {
      return (
        <aside className="block-recommendations" aria-label={t('doc.recommendations')}>
          <header className="block-recommendations__header">
            <IconLightbulb size={18} aria-hidden className="block-recommendations__icon" />
            <span className="block-recommendations__title">{t('doc.recommendations')}</span>
          </header>
          <div className="block-recommendations__body">
            <p className="block-recommendations__text">
              <InlineMarkdown text={block.body} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
            </p>
          </div>
        </aside>
      );
    }
    return (
      <aside className={`block-callout tone-${block.tone}`}>
        <TokenIcon token={block.icon ?? iconForTone(block.tone)} size={18} animated />
        <div>
          {block.title && (
            <strong>
              <InlineMarkdown
                text={block.title}
                sourceRefs={sourceRefs}
                onCiteClick={onCiteClick}
              />
            </strong>
          )}
          <p>
            <InlineMarkdown text={block.body} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
          </p>
        </div>
      </aside>
    );
  }
);

/**
 * Smart Code Block (Big Tech 2026 / Kimi): pinned filename/language + Copy;
 * optional file tabs; Code|Preview for HTML/CSS/SVG in ``sandbox="allow-scripts"``
 * without ``allow-same-origin`` (inline JS for live demos; opaque origin).
 * ``projectBlocks`` stitches document-wide HTML+CSS+JS into Preview when the
 * answer splits files with prose between them (kimi.ai multi-file pattern).
 * Python/Run stays deferred behind HITL + sandbox runtime (020).
 */
type CodeCopyState = 'idle' | 'copied' | 'failed';
type CodeViewMode = 'code' | 'preview';

const CODE_COPY_FEEDBACK_MS = 2000;

const CodeView = memo(
  ({
    blocks,
    projectBlocks,
    onPythonRun,
  }: {
    blocks: readonly CodeBlock[];
    projectBlocks?: readonly CodeBlock[];
    onPythonRun?: (sourceText: string) => void | Promise<void>;
  }) => {
    const bodyId = useId();
    const [active, setActive] = useState(0);
    // ``null`` = "no explicit choice yet": the mode follows the fence kind, so an HTML
    // demo opens in Просмотр immediately like kimi.ai (a Python fence stays Код).
    const [viewMode, setViewMode] = useState<CodeViewMode | null>(null);
    const [copyState, setCopyState] = useState<CodeCopyState>('idle');
    const [expanded, setExpanded] = useState(false);
    const [runBusy, setRunBusy] = useState(false);
    const [previewHeight, setPreviewHeight] = useState<number | null>(null);
    const previewFrameRef = useRef<HTMLIFrameElement | null>(null);
    const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    useEffect(
      () => () => {
        if (resetTimerRef.current !== null) clearTimeout(resetTimerRef.current);
      },
      []
    );

    const safeActive = Math.min(active, Math.max(blocks.length - 1, 0));
    const block = blocks[safeActive] ?? null;
    const language = block?.language.trim() ?? '';
    const filename = block?.filename?.trim() || '';
    const content = block?.content ?? '';
    const lineCount = codeLineCount(content);
    const hiddenLines = hiddenCodeLineCount(content);
    const needsCollapse = hiddenLines > 0;
    const displayContent = visibleCodeContent(content, expanded || !needsCollapse);
    const highlightedHtml = useMemo(
      () => (block ? highlightCode(displayContent, language || 'text') : ''),
      [block, displayContent, language]
    );
    const previewSrcDoc = useMemo(
      () => buildPreviewSrcDoc(blocks, safeActive, { projectBlocks }),
      [blocks, projectBlocks, safeActive]
    );
    const canPreview = previewSrcDoc !== null;
    const previewKind = block ? previewKindForLanguage(block.language) : null;
    const defaultMode: CodeViewMode =
      canPreview && (previewKind === 'html' || previewKind === 'svg') ? 'preview' : 'code';
    const mode = viewMode ?? defaultMode;
    const showingPreview = mode === 'preview' && previewSrcDoc !== null;
    const canRunPython =
      Boolean(onPythonRun) && isPythonLanguage(language) && content.trim().length > 0;

    const regionLabel = filename
      ? t('a11y.codeFile', { filename, language: language || 'text', lines: lineCount })
      : language
        ? t('a11y.code', { language, lines: lineCount })
        : t('a11y.codeNoLanguage', { lines: lineCount });

    const copyLabel =
      copyState === 'copied'
        ? t('action.copied')
        : copyState === 'failed'
          ? t('code.copyFailed')
          : t('code.copy');

    const announceCopy = useCallback((next: Exclude<CodeCopyState, 'idle'>) => {
      setCopyState(next);
      if (resetTimerRef.current !== null) clearTimeout(resetTimerRef.current);
      resetTimerRef.current = setTimeout(() => setCopyState('idle'), CODE_COPY_FEEDBACK_MS);
    }, []);

    const onCopy = useCallback(() => {
      if (!block) return;
      const write = navigator.clipboard?.writeText?.(block.content);
      if (!write) {
        announceCopy('failed');
        return;
      }
      void write.then(
        () => announceCopy('copied'),
        () => announceCopy('failed')
      );
    }, [announceCopy, block]);

    const onRun = useCallback(() => {
      if (!block || !onPythonRun || runBusy) return;
      setRunBusy(true);
      void Promise.resolve(onPythonRun(block.content)).finally(() => setRunBusy(false));
    }, [block, onPythonRun, runBusy]);

    const onSelectTab = useCallback((index: number) => {
      setActive(index);
      setExpanded(false);
      setCopyState('idle');
      setViewMode(null);
      setPreviewHeight(null);
    }, []);

    // The frame is opaque-origin: trust a height only when it comes from *this* frame.
    useEffect(() => {
      if (!showingPreview) return undefined;
      const onMessage = (event: MessageEvent) => {
        const frame = previewFrameRef.current;
        // ``!frame.contentWindow`` matters: without it a null ``event.source`` would
        // match a frame that has not attached yet and spoof a height.
        if (!frame || !frame.contentWindow || event.source !== frame.contentWindow) return;
        const height = readPreviewHeightMessage(event.data);
        if (height !== null) setPreviewHeight(height);
      };
      window.addEventListener('message', onMessage);
      return () => window.removeEventListener('message', onMessage);
    }, [showingPreview]);

    if (!block) return null;

    const showTabs = blocks.length > 1;

    return (
      <figure className={showingPreview ? 'block-code block-code--preview' : 'block-code'}>
        {showTabs ? (
          <div className="block-code__tabs" role="tablist" aria-label={t('code.files')}>
            {blocks.map((file, index) => {
              const tabName = file.filename?.trim() || file.language.trim() || 'text';
              const selected = index === safeActive;
              return (
                <button
                  key={`${tabName}-${index}`}
                  type="button"
                  role="tab"
                  id={`${bodyId}-tab-${index}`}
                  className={selected ? 'block-code__tab is-active' : 'block-code__tab'}
                  aria-selected={selected}
                  tabIndex={selected ? 0 : -1}
                  onClick={() => onSelectTab(index)}
                >
                  {tabName}
                </button>
              );
            })}
          </div>
        ) : null}
        <figcaption className="block-code__meta">
          <span
            className={filename ? 'block-code__lang' : 'block-code__lang block-code__lang--token'}
          >
            {filename || language || 'text'}
          </span>
          {filename && language ? <span className="block-code__lang-sub">{language}</span> : null}
          {canPreview ? (
            <div className="block-code__mode" role="group" aria-label={t('code.viewPreview')}>
              <button
                type="button"
                className={
                  showingPreview ? 'block-code__mode-btn' : 'block-code__mode-btn is-active'
                }
                aria-pressed={!showingPreview}
                onClick={() => {
                  setViewMode('code');
                  setPreviewHeight(null);
                }}
              >
                {t('code.viewCode')}
              </button>
              <button
                type="button"
                className={
                  showingPreview ? 'block-code__mode-btn is-active' : 'block-code__mode-btn'
                }
                aria-pressed={showingPreview}
                onClick={() => setViewMode('preview')}
              >
                {t('code.viewPreview')}
              </button>
            </div>
          ) : null}
          {canRunPython ? (
            <button
              type="button"
              className="block-code__mode-btn"
              disabled={runBusy}
              onClick={onRun}
              aria-label={runBusy ? t('code.runBusy') : t('code.run')}
              title={runBusy ? t('code.runBusy') : t('code.run')}
            >
              {runBusy ? t('code.runBusy') : t('code.run')}
            </button>
          ) : null}
          <IconButton
            size="sm"
            className="block-code__copy"
            aria-label={copyLabel}
            title={copyLabel}
            onClick={onCopy}
          >
            {copyState === 'copied' ? (
              <IconCheck size={14} aria-hidden />
            ) : (
              <KimiActionIcon name="copy" size={14} />
            )}
          </IconButton>
        </figcaption>
        {showingPreview ? (
          <iframe
            ref={previewFrameRef}
            className="block-code__preview"
            style={previewHeight !== null ? { height: `${previewHeight}px` } : undefined}
            title={t('code.previewFrame')}
            sandbox={PREVIEW_SANDBOX}
            referrerPolicy="no-referrer"
            srcDoc={previewSrcDoc}
          />
        ) : (
          <pre
            id={bodyId}
            className="block-code__pre"
            tabIndex={0}
            dir="ltr"
            role={showTabs ? 'tabpanel' : undefined}
            aria-labelledby={showTabs ? `${bodyId}-tab-${safeActive}` : undefined}
            aria-label={regionLabel}
          >
            <code
              className="block-code__source"
              data-language={block.language}
              // eslint-disable-next-line @eslint-react/dom-no-dangerously-set-innerhtml -- sugar-high escapes; plaintext fallback; covered by code-highlight.test.ts
              dangerouslySetInnerHTML={{ __html: highlightedHtml }}
            />
          </pre>
        )}
        {!showingPreview && needsCollapse ? (
          <button
            type="button"
            className="block-code__more"
            aria-expanded={expanded}
            aria-controls={bodyId}
            onClick={() => setExpanded(current => !current)}
          >
            {expanded ? t('code.showLess') : t('code.showMore', { count: hiddenLines })}
          </button>
        ) : null}
        <span className="sr-only" aria-live="polite">
          {copyState === 'copied'
            ? t('action.copied')
            : copyState === 'failed'
              ? t('code.copyFailed')
              : ''}
        </span>
      </figure>
    );
  }
);

const FormulaView = memo(({ block }: { block: FormulaBlock }) => (
  <div className="block-formula" title="LaTeX">
    <code>{block.latex}</code>
  </div>
));

/** Collapse «Технологии — Технологии и IT» when the value already carries the label. */
function kvDisplayParts(label: string, value: string): { title: string; detail: string | null } {
  const labelText = label.trim();
  const valueText = value.trim();
  const labelL = labelText.toLocaleLowerCase();
  const valueL = valueText.toLocaleLowerCase();
  if (!labelText) return { title: valueText, detail: null };
  if (!valueText) return { title: labelText, detail: null };
  if (valueL === labelL || valueL.startsWith(labelL)) {
    return { title: valueText, detail: null };
  }
  return { title: labelText, detail: valueText };
}

const KeyValueView = memo(
  ({ block, sourceRefs, onCiteClick }: { block: KeyValueBlock } & WithSources) => (
    <dl className="block-kv">
      {block.items.map(item => {
        const { title, detail } = kvDisplayParts(item.label, item.value);
        return (
          <div
            className={`kv-row${detail ? '' : ' kv-row--single'}`}
            key={`${item.label}-${item.value}`}
          >
            <dt>
              <TokenIcon token={item.icon} size={16} />
              <span className="kv-row__label">
                <InlineMarkdown text={title} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
              </span>
            </dt>
            {detail ? (
              <dd>
                <InlineMarkdown text={detail} sourceRefs={sourceRefs} onCiteClick={onCiteClick} />
              </dd>
            ) : null}
          </div>
        );
      })}
    </dl>
  )
);

const StepsView = memo(
  ({ block, sourceRefs, onCiteClick }: { block: StepsBlock } & WithSources) => (
    <ol className="block-steps">
      {block.items.map((item, i) => {
        const icon = item.icon ?? iconForStepStatus(item.status);
        return (
          <li key={i} className={item.status ? `step status-${item.status}` : 'step'}>
            <div className="step-marker">
              {/*
                Маркер несёт порядковый номер, пока не известно состояние: номер —
                факт из данных, а иконка статуса без статуса была бы выдумкой
                (и одинаковой у всех строк).
              */}
              {icon ? <TokenIcon token={icon} size={16} /> : <span aria-hidden>{i + 1}</span>}
            </div>
            <div className="step-body">
              <strong>
                <InlineMarkdown
                  text={item.title}
                  sourceRefs={sourceRefs}
                  onCiteClick={onCiteClick}
                />
              </strong>
              <p>
                <InlineMarkdown
                  text={item.body}
                  sourceRefs={sourceRefs}
                  onCiteClick={onCiteClick}
                />
              </p>
            </div>
          </li>
        );
      })}
    </ol>
  )
);

const ChartView = memo(({ block }: { block: ChartBlock }) => {
  const series = block.series[0];
  if (!series) return null;
  const max = Math.max(...series.values, 1);
  const w = 320;
  const h = 140;
  const pad = 16;
  const barW = (w - pad * 2) / series.values.length;

  if (block.kind === 'line') {
    const points = series.values
      .map((v, i) => {
        const x = pad + i * barW + barW / 2;
        const y = h - pad - (v / max) * (h - pad * 2);
        return `${x},${y}`;
      })
      .join(' ');
    return (
      <figure className="block-chart">
        {block.title && <figcaption>{block.title}</figcaption>}
        <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={block.title ?? series.name}>
          <polyline fill="none" stroke="var(--accent)" strokeWidth="2.5" points={points} />
        </svg>
        <div className="chart-labels">
          {block.labels.map(label => (
            <span key={label}>{label}</span>
          ))}
        </div>
      </figure>
    );
  }

  return (
    <figure className="block-chart">
      {block.title && <figcaption>{block.title}</figcaption>}
      <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={block.title ?? series.name}>
        {series.values.map((v, i) => {
          const bh = (v / max) * (h - pad * 2);
          const x = pad + i * barW + 4;
          const y = h - pad - bh;
          return (
            <rect
              key={block.labels[i] ?? i}
              x={x}
              y={y}
              width={Math.max(barW - 8, 4)}
              height={bh}
              rx={3}
              fill="var(--accent)"
              opacity={0.85}
            />
          );
        })}
      </svg>
      <div className="chart-labels">
        {block.labels.map(label => (
          <span key={label}>{label}</span>
        ))}
      </div>
    </figure>
  );
});

const WidgetView = memo(
  ({ block, surface }: { block: WidgetBlock; surface?: 'inline' | 'pane' }) => (
    <WidgetEmbed block={block} surface={surface} />
  )
);
