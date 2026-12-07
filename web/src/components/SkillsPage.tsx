import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import {
  fetchSkillFile,
  fetchSkillReference,
  listSkills,
  setSkillInstalled,
  type SkillCardSummary,
  type SkillDraftLimits,
  type SkillFileSummary,
} from '../api/client';
import { t } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import { saveTextFile } from '../lib/download';
import { userFacingErrorText } from '../lib/userFacingError';
import { buildSkillTree, skillFileName, type SkillFileNode } from '../lib/skillFiles';
import { useAssistantRuntime } from '../runtime/useRuntime';
import { SkillEditorDialog } from './SkillEditorDialog';
import {
  IconChevronDown,
  IconCopy,
  IconDownload,
  IconFileText,
  IconFolder,
  IconMoreHorizontal,
  IconPencil,
  IconRotateCw,
  IconSearch,
  IconSpark,
  IconTrash,
} from '../icons/kimiStroke';
import { KimiDialog } from './KimiDialog';
import { SkillDraftDialog } from './SkillDraftDialog';
import { PopoverSurface } from './ui/PopoverSurface';
import { SkillAreaIcon } from './ui/SkillAreaIcon';

export type SkillsPageProps = {
  activeTab: 'plugins' | 'skills';
  onTabChange: (tab: 'plugins' | 'skills') => void;
  /**
   * Kimi's "Try it" on the added-toast: attach the skill to the *next* message.
   * Optional because the page also renders where no composer exists; without it the
   * toast keeps the plain "added" wording instead of offering a dead button.
   */
  onUseSkill?: (name: string) => void;
};

/**: Skills whose frontmatter declares no area are grouped here, never guessed. */
const OTHER_AREA = 'other';

/**
 * Rail chip that filters the same sections down to the skills this user added.
 * It is a filter, not an area: the catalog stays one list (kimi.ai behaves the same).
 */
const ADDED_FILTER = '__added__';

/** Area id → catalog copy. The id vocabulary is owned by the backend (`SKILL_CATEGORIES`). */
const AREA_LABEL: Record<string, MessageKey> = {
  documents: 'skills.cat.documents',
  analysis: 'skills.cat.analysis',
  planning: 'skills.cat.planning',
  engineering: 'skills.cat.engineering',
  marketing: 'skills.cat.marketing',
  localization: 'skills.cat.localization',
  [OTHER_AREA]: 'skills.cat.other',
};

type ViewerState =
  | { status: 'loading'; path: string }
  | { status: 'error'; path: string; message: string }
  | { status: 'ready'; path: string; content: string; truncated: boolean };

type SkillSection = { id: string; label: string; items: SkillCardSummary[] };

function areaLabel(area: string): string {
  const key = AREA_LABEL[area];
  return key ? t(key) : area;
}

/**
 * Scroll the page container; jsdom has no ``scrollTo``, so callers must not assume it.
 * Production keeps the smooth jump — a missing method only means "already at the top".
 */
function scrollPageTo(page: HTMLElement | null, top: number): void {
  if (!page || typeof page.scrollTo !== 'function') return;
  page.scrollTo({ top, behavior: 'smooth' });
}

/** Folder tree of one skill; every row is a real file the API served in the listing. */
function SkillFileGlyph({ name }: { name: string }) {
  /* Kimi marks the file *kind* in the tree: `{}` for JSON, `T` for plain text, the
     language tag for source. A markdown file is the default document glyph, so a skill
     folder reads at a glance instead of as a column of identical icons. */
  const dot = name.lastIndexOf('.');
  const ext = dot > 0 ? name.slice(dot + 1).toLowerCase() : '';
  if (ext === 'json') {
    return (
      <span className="skill-tree__badge" aria-hidden>
        {'{}'}
      </span>
    );
  }
  if (ext === 'txt') {
    return (
      <span className="skill-tree__badge" aria-hidden>
        T
      </span>
    );
  }
  if (ext === 'py' || ext === 'ts' || ext === 'js' || ext === 'sh') {
    return (
      <span className="skill-tree__badge skill-tree__badge--code" aria-hidden>
        {ext}
      </span>
    );
  }
  return <IconFileText size={14} />;
}

function SkillTree({
  nodes,
  depth,
  activePath,
  onSelect,
}: {
  nodes: readonly SkillFileNode[];
  depth: number;
  activePath: string;
  onSelect: (path: string) => void;
}) {
  return (
    <ul className={`skill-tree${depth > 0 ? ' skill-tree--nested' : ''}`} role="tree">
      {nodes.map(node =>
        node.kind === 'file' ? (
          <li key={node.path} role="treeitem" aria-selected={node.path === activePath}>
            <button
              type="button"
              className={`skill-tree__file${node.path === activePath ? ' is-active' : ''}`}
              onClick={() => onSelect(node.path)}
              title={node.path}
            >
              <SkillFileGlyph name={node.name} />
              <span className="skill-tree__name">{node.name}</span>
            </button>
          </li>
        ) : (
          <li key={node.path} role="none" className="skill-tree__group">
            <div className="skill-tree__folder">
              <IconFolder size={14} />
              <span className="skill-tree__name">{node.name}</span>
            </div>
            <SkillTree
              nodes={node.children}
              depth={depth + 1}
              activePath={activePath}
              onSelect={onSelect}
            />
          </li>
        )
      )}
    </ul>
  );
}

/**
 * Каталог навыков — живые карточки из `GET /api/skills`, а не витрина-макет.
 *
 * Продукт уже содержит процедурные навыки (`skills/procedural/<skill>/SKILL.md`, открытый
 * формат Agent Skills), и агент читает ровно этот каталог. Страница читает тот же
 * источник, поэтому карточка на экране — это навык, который `skill_reference`
 * действительно загрузит (карточка-обманка предлагала бы несуществующее).
 *
 * Layout повторяет kimi.ai `/skills`: центрированная колонка, sticky-заголовок
 * (title + subtitle + поиск + «Настроить»), баннер «Документ в навык», рельса
 * областей со scroll-spy и стопки карточек. Подробности навыка — диалог с его
 * настоящим markdown-телом (уровень 3 progressive disclosure).
 */
export function SkillsPage({ onUseSkill }: SkillsPageProps) {
  const { userId, orgId } = useAssistantRuntime();
  const [cards, setCards] = useState<readonly SkillCardSummary[]>([]);
  const [categories, setCategories] = useState<readonly string[]>([]);
  const [draftLimits, setDraftLimits] = useState<SkillDraftLimits>({
    max_files: 0,
    max_file_bytes: 0,
    extensions: [],
  });
  const [draftOpen, setDraftOpen] = useState(false);
  const [totalCount, setTotalCount] = useState(0);
  const [listState, setListState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [listError, setListError] = useState('');
  const [reloadToken, setReloadToken] = useState(0);
  const [query, setQuery] = useState('');
  const [activeSection, setActiveSection] = useState('');
  const [addedOnly, setAddedOnly] = useState(false);
  const [pendingNames, setPendingNames] = useState<ReadonlySet<string>>(() => new Set());
  const [openMenuFor, setOpenMenuFor] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());
  const [searchOpen, setSearchOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [selected, setSelected] = useState<SkillCardSummary | null>(null);
  const [editing, setEditing] = useState<SkillCardSummary | null>(null);
  const [files, setFiles] = useState<readonly SkillFileSummary[]>([]);
  const [viewer, setViewer] = useState<ViewerState>({ status: 'loading', path: 'SKILL.md' });
  const [detailToken, setDetailToken] = useState(0);
  const pageRef = useRef<HTMLDivElement | null>(null);
  const headerRef = useRef<HTMLElement | null>(null);
  const catsRef = useRef<HTMLElement | null>(null);
  const customizeRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const sectionRef = useRef(new Map<string, HTMLElement>());
  const jumpRef = useRef(false);
  const fileAbortRef = useRef<AbortController | null>(null);
  const menuId = useId();

  useEffect(() => {
    const controller = new AbortController();
    /* Ask for the endpoint's largest page; `count` still reports the whole catalog. */
    listSkills(200, 0, userId, orgId, controller.signal)
      .then(page => {
        if (controller.signal.aborted) return;
        setCards(page.items);
        setTotalCount(page.count);
        setCategories(page.categories);
        setDraftLimits(page.draft_limits ?? { max_files: 0, max_file_bytes: 0, extensions: [] });
        /* Land the rail on the first area that actually has cards. */
        const firstArea =
          page.categories.find(id =>
            page.items.some(card => (card.category ?? OTHER_AREA) === id)
          ) ??
          page.items[0]?.category ??
          OTHER_AREA;
        setActiveSection(current => current || firstArea);
        setListState('ready');
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setListError(userFacingErrorText(err, t('skills.loadFailed')));
        setListState('error');
      });
    return () => controller.abort();
  }, [reloadToken, userId, orgId]);

  const q = query.trim().toLowerCase();
  const matchCard = (card: SkillCardSummary) =>
    !q || card.name.toLowerCase().includes(q) || card.description.toLowerCase().includes(q);

  const order = categories.length
    ? categories
    : Array.from(new Set(cards.map(card => card.category ?? OTHER_AREA)));

  const sections: SkillSection[] = order
    .map(id => ({
      id,
      label: areaLabel(id),
      items: cards.filter(
        card =>
          (card.category ?? OTHER_AREA) === id &&
          matchCard(card) &&
          /* "Добавлено" is the same sections with the removed cards dropped, so an
             installed skill never appears twice and the layout does not jump. */
          (!addedOnly || card.installed)
      ),
    }))
    .filter(section => section.items.length > 0);

  /* Rail chips ignore the added filter: it must stay possible to leave the filter even
     when nothing is added (Kimi keeps the area chips visible in that state too). */
  const railAreas = order
    .map(id => ({ id, label: areaLabel(id) }))
    .filter(area =>
      cards.some(card => (card.category ?? OTHER_AREA) === area.id && matchCard(card))
    );

  const emptyCatalog = listState === 'ready' && railAreas.length === 0;
  const addedEmpty = listState === 'ready' && addedOnly && !cards.some(card => card.installed);

  const jumpTo = useCallback((id: string) => {
    const page = pageRef.current;
    const section = sectionRef.current.get(id);
    if (!page || !section) return;
    setAddedOnly(false);
    const barHeight = (headerRef.current?.offsetHeight ?? 0) + (catsRef.current?.offsetHeight ?? 0);
    const top =
      section.getBoundingClientRect().top - page.getBoundingClientRect().top + page.scrollTop;
    jumpRef.current = true;
    setActiveSection(id);
    /* kimi.ai lands the section title 8px below the sticky category rail. */
    scrollPageTo(page, Math.max(0, top - barHeight - 8));
  }, []);

  const selectAddedFilter = useCallback(() => {
    setAddedOnly(true);
    setActiveSection(ADDED_FILTER);
    scrollPageTo(pageRef.current, 0);
  }, []);

  /* Scroll-spy: the rail follows the section crossing the sticky head. */
  useEffect(() => {
    const page = pageRef.current;
    if (!page) return;
    const onScroll = () => {
      if (q || addedOnly) return;
      const barHeight =
        (headerRef.current?.offsetHeight ?? 0) + (catsRef.current?.offsetHeight ?? 0);
      const line = page.getBoundingClientRect().top + barHeight + 9;
      let current: string | null = null;
      for (const [id, element] of sectionRef.current) {
        if (element.getBoundingClientRect().top <= line) current = id;
      }
      if (current && !jumpRef.current) setActiveSection(current);
      jumpRef.current = false;
    };
    page.addEventListener('scroll', onScroll, { passive: true });
    return () => page.removeEventListener('scroll', onScroll);
  }, [q, sections.length, addedOnly]);

  /* The rail parks under the header, so its sticky offset is the header's *measured*
     height. A hardcoded 128px leaves a slit above the rail at 100% zoom and lets the
     rail slide underneath the header as soon as the subtitle wraps (narrow window,
     page zoom, larger default font). */
  useLayoutEffect(() => {
    const page = pageRef.current;
    const header = headerRef.current;
    if (!page || !header) return;
    const sync = () => {
      const height = header.getBoundingClientRect().height;
      if (height > 0) {
        page.style.setProperty('--market-chrome-h', `${Math.ceil(height)}px`);
      }
    };
    sync();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(sync);
    observer.observe(header);
    return () => observer.disconnect();
  }, []);

  const toggleExpanded = (id: string) => {
    setExpanded(previous => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  /**
   * Add / remove one skill for this user. The list is patched from the *server's* answer,
   * not from the click, so a rejected write cannot leave a card claiming a state the agent
   * does not have.
   */
  const applyInstalled = useCallback(
    async (card: SkillCardSummary, next: boolean) => {
      if (pendingNames.has(card.name)) return;
      setPendingNames(previous => new Set(previous).add(card.name));
      try {
        const state = await setSkillInstalled(card.name, next, userId, orgId);
        setCards(previous => {
          /* A user skill has no shipped default to restore: removal deleted the row, so
             the card must leave the list instead of turning into "Добавить". */
          if (card.origin === 'user' && !state.installed) {
            return previous.filter(item => item.name !== state.name);
          }
          return previous.map(item =>
            item.name === state.name ? { ...item, installed: state.installed } : item
          );
        });
        if (state.installed && onUseSkill) {
          /* Kimi's "Try it": the chip only becomes real once the composer pins it, so the
             action hands the name to the shell instead of pretending on this page. The
             longer duration is for the button — 3 s is tuned for passive confirmations. */
          toast.success(
            <span className="toast-action">
              <span>{t('skills.addedToast', { name: state.name })}</span>
              <button
                type="button"
                className="toast-action__button"
                onClick={() => {
                  toast.dismiss();
                  onUseSkill(state.name);
                }}
              >
                {t('skills.tryIt')}
              </button>
            </span>,
            { duration: 6000 }
          );
        } else if (state.installed) {
          toast.success(t('skills.addedToast', { name: state.name }));
        } else {
          toast.success(t('skills.removedToast', { name: state.name }));
        }
      } catch (err) {
        toast.error(userFacingErrorText(err, t('skills.stateFailed')));
      } finally {
        setPendingNames(previous => {
          const pending = new Set(previous);
          pending.delete(card.name);
          return pending;
        });
      }
    },
    [onUseSkill, pendingNames, userId, orgId]
  );

  /* Card menu "Скачать": the same body the detail view shows, as one markdown file. */
  const downloadSkill = useCallback(
    async (card: SkillCardSummary) => {
      try {
        const payload = await fetchSkillReference(card.name, userId, orgId);
        saveTextFile(payload.content, `${card.name}.md`);
      } catch (err) {
        toast.error(userFacingErrorText(err, t('skills.detailFailed')));
      }
    },
    [userId, orgId]
  );

  /**
   * «Документ в навык» opens only when the server advertises a parser: a dialog that
   * always ends in a 503 is worse than an honest "coming later" toast.
   */
  const openDraftDialog = useCallback(() => {
    if (draftLimits.max_files === 0) {
      toast(t('skills.uploadSoon'));
      return;
    }
    setDraftOpen(true);
  }, [draftLimits.max_files]);

  /**
   * Card menu trigger. The panel is portaled and repositioned on every scroll, so it
   * cannot be left behind by the page — an in-flow `position: absolute` menu scrolls
   * with the card and (near the fold) is clipped by the scroll container.
   */
  const menuAnchorRef = useRef<HTMLElement | null>(null);
  const openMenuCard = openMenuFor ? (cards.find(card => card.name === openMenuFor) ?? null) : null;

  const openSkill = (card: SkillCardSummary) => {
    fileAbortRef.current?.abort();
    setSelected(card);
    setFiles([]);
    setViewer({ status: 'loading', path: 'SKILL.md' });
    setDetailToken(token => token + 1);
  };

  /**
   * Kimi's «Использовать» is not "open": it attaches the skill to the *next* message.
   * The composer owns that pin, so this page only hands the name over and the shell
   * switches to the chat with the chip visible. Without a composer (the page is also
   * mounted standalone) opening the detail is the honest fallback — a button that does
   * nothing would be worse than one that shows what it is about to attach.
   */
  const pinSkill = (card: SkillCardSummary) => {
    if (onUseSkill) onUseSkill(card.name);
    else openSkill(card);
  };

  /* Detail loads when the dialog opens (or on retry); closing aborts the request. */
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    fetchSkillReference(selected.name, userId, orgId, controller.signal)
      .then(payload => {
        if (controller.signal.aborted) return;
        setFiles(payload.files);
        setViewer({
          status: 'ready',
          path: payload.path,
          content: payload.content,
          truncated: payload.truncated,
        });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setViewer({
          status: 'error',
          path: 'SKILL.md',
          message: userFacingErrorText(err, t('skills.detailFailed')),
        });
      });
    return () => controller.abort();
  }, [selected, detailToken, userId, orgId]);

  /* Any pending file fetch dies with the dialog — a late body must not replace a new one. */
  useEffect(
    () => () => {
      fileAbortRef.current?.abort();
      fileAbortRef.current = null;
    },
    [selected]
  );

  const selectFile = useCallback(
    (path: string) => {
      if (!selected) return;
      if (viewer.status === 'ready' && viewer.path === path) return;
      fileAbortRef.current?.abort();
      const controller = new AbortController();
      fileAbortRef.current = controller;
      setViewer({ status: 'loading', path });
      fetchSkillFile(selected.name, path, userId, orgId, controller.signal)
        .then(payload => {
          if (controller.signal.aborted) return;
          setViewer({
            status: 'ready',
            path: payload.path,
            content: payload.content,
            truncated: payload.truncated,
          });
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setViewer({
            status: 'error',
            path,
            message: userFacingErrorText(err, t('skills.detailFailed')),
          });
        });
    },
    [selected, viewer, userId, orgId]
  );

  const tree = useMemo(() => buildSkillTree(files), [files]);

  const copyFile = () => {
    if (viewer.status !== 'ready') return;
    void navigator.clipboard
      ?.writeText(viewer.content)
      .then(() => toast.success(t('skills.copied')))
      .catch(() => toast.error(t('skills.copyFailed')));
  };

  const downloadFile = () => {
    if (viewer.status !== 'ready') return;
    saveTextFile(viewer.content, skillFileName(viewer.path));
  };

  return (
    <div className="market-page market-page--skills" data-zone="ZONE_BODY" ref={pageRef}>
      <div className="market-page__inner">
        <header className="market-page__header market-page__header--bar" ref={headerRef}>
          <div className="market-page__heading">
            <h1>{t('nav.skills')}</h1>
            <p>{t('skills.subtitle')}</p>
          </div>
          <div className="market-page__actions">
            <div className={`market-search-switch${searchOpen ? ' is-open' : ''}`}>
              {searchOpen ? (
                <label className="market-page__search market-page__search--grow">
                  <IconSearch size={18} />
                  <input
                    ref={searchRef}
                    type="search"
                    value={query}
                    autoFocus
                    onChange={e => setQuery(e.target.value)}
                    onBlur={() => {
                      if (!query) setSearchOpen(false);
                    }}
                    onKeyDown={e => {
                      if (e.key === 'Escape') {
                        setQuery('');
                        setSearchOpen(false);
                      }
                    }}
                    placeholder={t('skills.search')}
                    aria-label={t('skills.search')}
                  />
                </label>
              ) : (
                <button
                  type="button"
                  className="market-icon-button icon-hover"
                  aria-label={t('skills.search')}
                  title={t('skills.search')}
                  onClick={() => setSearchOpen(true)}
                >
                  <IconSearch size={18} />
                </button>
              )}
            </div>
            <div className="market-page__customize" ref={customizeRef}>
              <button
                type="button"
                className="market-primary-action"
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                aria-controls={menuId}
                onClick={() => setMenuOpen(v => !v)}
              >
                <span>{t('skills.customize')}</span>
                <IconChevronDown size={16} />
              </button>
              <PopoverSurface
                open={menuOpen}
                rootRef={customizeRef}
                side="bottom"
                align="end"
                gap={4}
                id={menuId}
                className="market-menu"
                role="menu"
                onDismiss={() => setMenuOpen(false)}
              >
                <button
                  type="button"
                  role="menuitem"
                  className="kimi-dd__item"
                  onClick={() => {
                    setMenuOpen(false);
                    openDraftDialog();
                  }}
                >
                  <span className="kimi-dd__item-text">
                    <span className="kimi-dd__item-label">
                      {t('skills.bannerTitle')}
                      <span className="market-menu__badge">{t('skills.menu.beta')}</span>
                    </span>
                    <span className="kimi-dd__item-desc">{t('skills.menu.documentDesc')}</span>
                  </span>
                </button>
              </PopoverSurface>
            </div>
          </div>
        </header>

        <section className="market-banner">
          <span className="market-banner__art" aria-hidden>
            <span className="market-banner__sheet">
              <IconFileText size={26} />
            </span>
            <span className="market-banner__spark">
              <IconSpark size={14} />
            </span>
          </span>
          <div className="market-banner__copy">
            <div className="market-banner__title">{t('skills.bannerTitle')}</div>
            <div className="market-banner__desc">{t('skills.bannerBody')}</div>
          </div>
          <button type="button" className="market-banner__action" onClick={openDraftDialog}>
            {t('skills.upload')}
          </button>
        </section>

        {listState === 'ready' && totalCount > cards.length ? (
          <p className="market-note">
            {t('skills.truncatedCatalog', {
              shown: String(cards.length),
              total: String(totalCount),
            })}
          </p>
        ) : null}

        {railAreas.length > 0 ? (
          <nav
            className="market-page__cats market-page__cats--bar"
            aria-label={t('skills.cats')}
            ref={catsRef}
          >
            <div className="market-cats__scroll" role="tablist">
              {/* Kimi pins "Добавлено" first: the user's own set stays one click away. */}
              <button
                type="button"
                role="tab"
                aria-selected={addedOnly}
                className={`market-cat${addedOnly ? ' is-active' : ''}`}
                onClick={selectAddedFilter}
              >
                {t('skills.added')}
              </button>
              {railAreas.map(area => (
                <button
                  key={area.id}
                  type="button"
                  role="tab"
                  aria-selected={!addedOnly && activeSection === area.id}
                  className={`market-cat${!addedOnly && activeSection === area.id ? ' is-active' : ''}`}
                  onClick={() => jumpTo(area.id)}
                >
                  {area.label}
                </button>
              ))}
            </div>
          </nav>
        ) : null}

        {listState === 'loading' ? (
          <div className="market-state" aria-busy="true" aria-live="polite">
            <span className="market-state__spinner" aria-hidden />
            <p className="market-state__text">{t('skills.loading')}</p>
          </div>
        ) : null}

        {listState === 'error' ? (
          <div className="market-state" role="alert">
            <p className="market-state__text">{listError}</p>
            <button
              type="button"
              className="market-state__retry"
              onClick={() => {
                setListState('loading');
                setReloadToken(token => token + 1);
              }}
            >
              <IconRotateCw size={16} />
              <span>{t('skills.retry')}</span>
            </button>
          </div>
        ) : null}

        {emptyCatalog ? (
          <div className="market-state">
            <p className="market-state__text">
              {q ? t('skills.noMatches', { query: query.trim() }) : t('skills.empty')}
            </p>
          </div>
        ) : null}

        {addedEmpty ? (
          <div className="market-state">
            <p className="market-state__text">{t('skills.addedEmpty')}</p>
          </div>
        ) : null}

        {sections.map(section => {
          const expandedNow = expanded.has(section.id) || Boolean(q);
          const sectionCards = expandedNow ? section.items : section.items.slice(0, 10);
          const tail = section.items.slice(10);
          return (
            <section
              key={section.id}
              className="market-skill-section"
              aria-label={section.label}
              ref={element => {
                if (element) sectionRef.current.set(section.id, element);
                else sectionRef.current.delete(section.id);
              }}
            >
              <h2 className="market-skill-section__title">{section.label}</h2>
              <div className="market-list market-list--skills">
                {sectionCards.map(card => (
                  <article key={card.name} className="market-card market-card--skill">
                    <div className="skill-card__main">
                      <span
                        className="skill-card__icon"
                        data-area={card.category ?? OTHER_AREA}
                        aria-hidden
                      >
                        <SkillAreaIcon area={card.category ?? OTHER_AREA} size={24} />
                      </span>
                      <div className="skill-card__content">
                        <div className="skill-card__title-row">
                          <button
                            type="button"
                            className="skill-card__title skill-card__title-button"
                            aria-label={t('skills.openNamed', { name: card.name })}
                            onClick={() => openSkill(card)}
                          >
                            {card.name}
                          </button>
                          <div className="skill-card__cta">
                            {card.installed ? (
                              <>
                                <button
                                  type="button"
                                  className="skill-card__action"
                                  aria-label={t('skills.useNamed', { name: card.name })}
                                  onClick={() => pinSkill(card)}
                                >
                                  {t('skills.use')}
                                </button>
                                <button
                                  type="button"
                                  className="skill-card__more icon-hover"
                                  aria-label={t('skills.actions')}
                                  aria-haspopup="menu"
                                  aria-expanded={openMenuFor === card.name}
                                  onClick={event => {
                                    menuAnchorRef.current = event.currentTarget;
                                    setOpenMenuFor(current =>
                                      current === card.name ? null : card.name
                                    );
                                  }}
                                >
                                  <IconMoreHorizontal size={16} />
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                className="skill-card__action"
                                disabled={pendingNames.has(card.name)}
                                onClick={() => void applyInstalled(card, true)}
                              >
                                {t('skills.add')}
                              </button>
                            )}
                          </div>
                        </div>
                        <div className="skill-card__meta">
                          <span className="skill-card__meta-item">
                            {card.origin === 'user' ? t('skills.originUser') : t('skills.builtIn')}
                            {' · v'}
                            {card.version}
                          </span>
                          {card.has_reference ? (
                            <>
                              <span className="skill-card__meta-divider" aria-hidden />
                              <span className="skill-card__meta-item">
                                {t('skills.hasReference')}
                              </span>
                            </>
                          ) : null}
                        </div>
                      </div>
                    </div>
                    <p className="skill-card__desc">{card.description}</p>
                  </article>
                ))}
              </div>
              {!expandedNow && tail.length > 0 ? (
                <button
                  type="button"
                  className="market-skill-overflow"
                  onClick={() => toggleExpanded(section.id)}
                >
                  {t('plugins.viewMore')} {tail.length}
                </button>
              ) : null}
            </section>
          );
        })}
      </div>

      {/* One card menu for the whole page: portaled and repositioned on scroll, so it
          cannot drift away from its trigger or be clipped by the scroll container. */}
      <PopoverSurface
        open={openMenuCard !== null}
        rootRef={menuAnchorRef}
        side="bottom"
        align="end"
        gap={6}
        className="skill-card__menu"
        role="menu"
        onDismiss={() => setOpenMenuFor(null)}
      >
        {openMenuCard ? (
          <>
            <button
              type="button"
              role="menuitem"
              className="skill-card__menu-item"
              onClick={() => {
                const card = openMenuCard;
                setOpenMenuFor(null);
                openSkill(card);
              }}
            >
              <IconFileText size={15} />
              <span>{t('skills.open')}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="skill-card__menu-item"
              onClick={() => {
                const card = openMenuCard;
                setOpenMenuFor(null);
                void downloadSkill(card);
              }}
            >
              <IconDownload size={15} />
              <span>{t('skills.download')}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="skill-card__menu-item skill-card__menu-item--danger"
              onClick={() => {
                const card = openMenuCard;
                setOpenMenuFor(null);
                void applyInstalled(card, false);
              }}
            >
              <IconTrash size={15} />
              <span>{t('skills.remove')}</span>
            </button>
          </>
        ) : null}
      </PopoverSurface>

      {draftOpen ? (
        <SkillDraftDialog
          open
          onClose={() => setDraftOpen(false)}
          maxFiles={draftLimits.max_files}
          maxFileBytes={draftLimits.max_file_bytes}
          extensions={draftLimits.extensions}
          onSaved={() => {
            /* The card comes from the same store the agent reads, so a reload is the
               only way to show it: no optimistic card that could differ from the row. */
            setListState('loading');
            setReloadToken(token => token + 1);
          }}
        />
      ) : null}

      <KimiDialog
        open={selected !== null}
        title={selected?.name ?? ''}
        description={
          selected
            ? `${areaLabel(selected.category ?? OTHER_AREA)} · ${t('skills.version', {
                version: selected.version,
              })}`
            : undefined
        }
        closeLabel={t('skills.close')}
        onClose={() => setSelected(null)}
        size="lg"
        actions={
          <>
            {onUseSkill && selected ? (
              <button
                type="button"
                className="skill-detail__action"
                onClick={() => {
                  const name = selected.name;
                  setSelected(null);
                  onUseSkill(name);
                }}
              >
                {t('skills.tryIt')}
              </button>
            ) : null}
            {selected?.origin === 'user' ? (
              <button
                type="button"
                className="skill-detail__tool icon-hover"
                aria-label={t('skills.editNamed', { name: selected.name })}
                title={t('skills.edit')}
                onClick={() => {
                  const card = selected;
                  setSelected(null);
                  setEditing(card);
                }}
              >
                <IconPencil size={16} />
              </button>
            ) : null}
            <button
              type="button"
              className="skill-detail__tool icon-hover"
              aria-label={t('skills.download')}
              title={t('skills.download')}
              disabled={viewer.status !== 'ready'}
              onClick={downloadFile}
            >
              <IconDownload size={16} />
            </button>
          </>
        }
      >
        <div className="skill-detail">
          <aside className="skill-detail__rail">
            <div className="skill-detail__group">
              <div className="skill-detail__section-title">{t('skills.overview')}</div>
              <p className="skill-detail__desc">{selected?.description}</p>
              <p className="skill-detail__author">
                {selected?.origin === 'user' ? t('skills.originUser') : t('skills.builtIn')}
              </p>
            </div>
            {tree.length > 0 ? (
              <nav className="skill-detail__group" aria-label={t('skills.files')}>
                <div className="skill-detail__section-title">{t('skills.files')}</div>
                <SkillTree nodes={tree} depth={0} activePath={viewer.path} onSelect={selectFile} />
              </nav>
            ) : null}
          </aside>
          <section className="skill-detail__pane">
            <header className="skill-detail__toolbar">
              <span className="skill-detail__filename">{skillFileName(viewer.path)}</span>
              <div className="skill-detail__tools">
                <button
                  type="button"
                  className="skill-detail__tool icon-hover"
                  aria-label={t('skills.copy')}
                  title={t('skills.copy')}
                  disabled={viewer.status !== 'ready'}
                  onClick={copyFile}
                >
                  <IconCopy size={16} />
                </button>
                <button
                  type="button"
                  className="skill-detail__tool icon-hover"
                  aria-label={t('skills.download')}
                  title={t('skills.download')}
                  disabled={viewer.status !== 'ready'}
                  onClick={downloadFile}
                >
                  <IconDownload size={16} />
                </button>
              </div>
            </header>
            <div className="skill-detail__scroll">
              {viewer.status === 'loading' ? (
                <p className="skill-detail__state">{t('skills.detailLoading')}</p>
              ) : null}
              {viewer.status === 'error' ? (
                <div className="skill-detail__state" role="alert">
                  <p>{viewer.message}</p>
                  {selected ? (
                    <button
                      type="button"
                      className="market-state__retry"
                      onClick={() => {
                        if (files.length === 0) {
                          setViewer({ status: 'loading', path: viewer.path });
                          setDetailToken(token => token + 1);
                          return;
                        }
                        selectFile(viewer.path);
                      }}
                    >
                      <IconRotateCw size={16} />
                      <span>{t('skills.retry')}</span>
                    </button>
                  ) : null}
                </div>
              ) : null}
              {viewer.status === 'ready' ? (
                <>
                  {/* Kimi shows the file as it is, frontmatter included: the pane is a file
                      viewer, not a document renderer, and an editor's first job is to show
                      exactly the bytes that will be saved. */}
                  <pre className="skill-detail__source">{viewer.content}</pre>
                  {viewer.truncated ? (
                    <p className="skill-detail__note">{t('skills.truncated')}</p>
                  ) : null}
                </>
              ) : null}
            </div>
          </section>
        </div>
      </KimiDialog>

      {editing ? (
        <SkillEditorDialog
          open
          name={editing.name}
          hasReference={editing.has_reference}
          onClose={() => setEditing(null)}
          onSaved={card => {
            setEditing(null);
            /* The server's card is the truth: a save can change the description and the
               reference flag, and the list must not keep the pre-edit copy. */
            setCards(previous =>
              previous.map(item => (item.name === card.name ? { ...item, ...card } : item))
            );
          }}
        />
      ) : null}
    </div>
  );
}
