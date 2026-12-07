import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { IconSearch } from '../icons/kimiStroke';
import {
  FEATURED_PLUGIN_IDS,
  PLUGIN_CATEGORIES,
  PLUGIN_SECTION_VISIBLE,
  type PluginSectionId,
} from '../lib/pluginLayout';
import { missingCredentialKeys, type PluginItem } from '../lib/pluginCatalog';
import { usePluginCatalog } from '../lib/usePluginCatalog';
import { t } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import { PluginInstallDialog } from './PluginInstallDialog';
import { PluginLogo } from './ui/PluginLogo';

export type PluginsPageProps = {
  activeTab: 'plugins' | 'skills';
  onTabChange: (tab: 'plugins' | 'skills') => void;
  /**
   * «Использовать»: передаёт носитель в чат. Страница не решает, как инструмент работает —
   * документный инструмент отдаёт файл по названному формату (ADR-0043 A2), и вставляет
   * эту просьбу composer, а не притворяется переключателем.
   */
  onUsePlugin?: (plugin: PluginItem) => void;
};

type PluginSection = {
  id: PluginSectionId;
  labelKey: string;
  items: PluginItem[];
};

/**
 * kimi.ai `/plugins`: one centred 800px column. The sticky head holds the
 * 56/24 page header (20/28 title, 32px search capsule) and the 36px category
 * rail; the rail scroll-jumps between stacked sections, each a 2-up grid of
 * 392×82 cards with a "View …" overflow row.
 *
 * The cards are `GET /api/plugins`, not a browser mock: a card marked installed is a tool
 * this deployment actually runs (ADR-0043 S3). Sections the catalog has nothing for are
 * not drawn at all — an empty heading promises a shelf that does not exist.
 */
export function PluginsPage({ onUsePlugin }: PluginsPageProps) {
  const [query, setQuery] = useState('');
  const [activeSection, setActiveSection] = useState<PluginSectionId>('installed');
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());
  const [installTarget, setInstallTarget] = useState<PluginItem | null>(null);
  const pageRef = useRef<HTMLDivElement | null>(null);
  const stickyRef = useRef<HTMLDivElement | null>(null);
  const sectionRef = useRef(new Map<string, HTMLElement>());
  const jumpRef = useRef(false);
  const catalog = usePluginCatalog();

  const sections: PluginSection[] = useMemo(() => {
    const byId = new Map(catalog.items.map(plugin => [plugin.id, plugin] as const));
    const featured = FEATURED_PLUGIN_IDS.map(id => byId.get(id)).filter(
      (plugin): plugin is PluginItem => plugin !== undefined
    );
    return PLUGIN_CATEGORIES.map(({ id, labelKey }) => ({
      id,
      labelKey,
      items:
        id === 'installed'
          ? catalog.items.filter(plugin => plugin.installed)
          : id === 'featured'
            ? featured
            : catalog.items.filter(plugin => plugin.category === id),
      /* Пустые разделы не рисуются и не попадают в рельс: каталог этого развёртывания
         короче витрины Kimi, и «висячий» заголовок с вкладкой в пустоту читаются как
         сломанная вёрстка. */
    })).filter(section => section.items.length > 0);
  }, [catalog.items]);

  const q = query.trim().toLowerCase();
  const visibleSections = useMemo(() => {
    if (!q) return sections;
    return sections
      .map(section => ({
        ...section,
        items: section.items.filter(
          plugin =>
            plugin.name.toLowerCase().includes(q) || plugin.description.toLowerCase().includes(q)
        ),
      }))
      .filter(section => section.items.length > 0);
  }, [q, sections]);

  /* Проверка после настройки: каталог перечитывается, а диалог держит последнюю карточку —
     во время запроса список пуст, и без снимка диалог бы схлопнулся. */
  const installItem = installTarget
    ? (catalog.items.find(plugin => plugin.id === installTarget.id) ?? installTarget)
    : null;

  const checkInstall = useCallback(() => {
    catalog.reload();
  }, [catalog]);

  const jumpTo = useCallback((id: PluginSectionId) => {
    const page = pageRef.current;
    const section = sectionRef.current.get(id);
    if (!page || !section) return;
    const stickyHeight = stickyRef.current?.offsetHeight ?? 0;
    const top =
      section.getBoundingClientRect().top - page.getBoundingClientRect().top + page.scrollTop;
    jumpRef.current = true;
    setActiveSection(id);
    page.scrollTo({ top: Math.max(0, top - stickyHeight), behavior: 'smooth' });
  }, []);

  /* Scroll-spy: the rail follows the section crossing the sticky head. */
  useEffect(() => {
    const page = pageRef.current;
    if (!page) return;
    const onScroll = () => {
      if (q) return;
      const stickyHeight = stickyRef.current?.offsetHeight ?? 0;
      const line = page.getBoundingClientRect().top + stickyHeight + 1;
      let current: PluginSectionId | null = null;
      for (const [id, element] of sectionRef.current) {
        if (element.getBoundingClientRect().top <= line) current = id as PluginSectionId;
      }
      if (current && !jumpRef.current) setActiveSection(current);
      jumpRef.current = false;
    };
    page.addEventListener('scroll', onScroll, { passive: true });
    return () => page.removeEventListener('scroll', onScroll);
  }, [q]);

  const toggleExpanded = (id: PluginSectionId) => {
    setExpanded(previous => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleAction = (plugin: PluginItem) => {
    if (plugin.installed) {
      onUsePlugin?.(plugin);
      return;
    }
    setInstallTarget(plugin);
  };

  return (
    <div className="market-page" data-zone="ZONE_BODY" ref={pageRef}>
      <div className="market-page__inner">
        <div className="market-page__sticky" ref={stickyRef}>
          <header className="market-page__header">
            <div className="market-page__heading">
              <h1>{t('plugins.title')}</h1>
              <p>{t('plugins.subtitle')}</p>
            </div>
            <label className="market-page__search">
              <IconSearch size={18} />
              <input
                type="search"
                value={query}
                onChange={e => setQuery(e.target.value)}
                placeholder={t('plugins.search')}
                aria-label={t('plugins.search')}
              />
            </label>
          </header>

          <nav className="market-page__cats" aria-label={t('plugins.tabs')}>
            <div className="market-cats__scroll" role="tablist">
              {sections.map(cat => (
                <button
                  key={cat.id}
                  type="button"
                  role="tab"
                  aria-selected={activeSection === cat.id}
                  className={`market-cat${activeSection === cat.id ? ' is-active' : ''}`}
                  onClick={() => jumpTo(cat.id)}
                >
                  {t(cat.labelKey as MessageKey)}
                </button>
              ))}
            </div>
          </nav>
        </div>

        {catalog.failed ? (
          <p className="market-page__status" role="status">
            {t('plugins.catalogUnavailable')}
          </p>
        ) : catalog.loading ? (
          <p className="market-page__status" role="status">
            {t('plugins.catalogLoading')}
          </p>
        ) : q && visibleSections.length === 0 ? (
          <p className="market-page__status" role="status">
            {t('plugins.searchEmpty')}
          </p>
        ) : null}

        {visibleSections.map(section => {
          const expandedNow = expanded.has(section.id) || Boolean(q);
          const cards = expandedNow
            ? section.items
            : section.items.slice(0, PLUGIN_SECTION_VISIBLE);
          const tail = section.items.slice(PLUGIN_SECTION_VISIBLE);
          return (
            <section
              key={section.id}
              className={`market-plugin-section${section.id === 'installed' ? ' is-first' : ''}`}
              aria-label={t(section.labelKey as MessageKey)}
              ref={element => {
                if (element) sectionRef.current.set(section.id, element);
                else sectionRef.current.delete(section.id);
              }}
            >
              {section.id !== 'installed' ? (
                <h2 className="market-plugin-section__title">
                  {t(section.labelKey as MessageKey)}
                </h2>
              ) : null}
              <div className="market-list">
                {cards.map(plugin => (
                  <article key={plugin.id} className="market-card">
                    <span className="market-card__icon" aria-hidden>
                      <PluginLogo
                        id={plugin.id}
                        name={plugin.name}
                        accent={plugin.accent}
                        size={46}
                      />
                    </span>
                    <div className="market-card__body">
                      <h3 className="market-card__title">{plugin.name}</h3>
                      <p className="market-card__desc">{plugin.description}</p>
                      {!plugin.installed && missingCredentialKeys(plugin).length > 0 ? (
                        <p className="market-card__note">
                          {t('plugins.missingKeys', {
                            keys: missingCredentialKeys(plugin).join(', '),
                          })}
                        </p>
                      ) : null}
                    </div>
                    <div className="market-card__actions">
                      <button
                        type="button"
                        className="market-card__cta"
                        onClick={() => handleAction(plugin)}
                      >
                        {plugin.installed ? t('plugins.use') : t('plugins.install')}
                      </button>
                    </div>
                  </article>
                ))}
              </div>
              {!expandedNow && tail.length > 0 ? (
                <button
                  type="button"
                  className="market-plugin-overflow"
                  onClick={() => toggleExpanded(section.id)}
                >
                  <span className="market-plugin-overflow__icons" aria-hidden>
                    {tail.slice(0, 3).map(plugin => (
                      <span key={plugin.id} className="market-plugin-overflow__icon">
                        <PluginLogo
                          id={plugin.id}
                          name={plugin.name}
                          accent={plugin.accent}
                          size={24}
                        />
                      </span>
                    ))}
                  </span>
                  <span className="market-plugin-overflow__label">
                    {t('plugins.viewMore')}{' '}
                    {tail
                      .slice(0, 2)
                      .map(plugin => plugin.name)
                      .join(', ')}
                    {tail.length > 2 ? ` ${t('plugins.andMore', { count: tail.length - 2 })}` : ''}
                  </span>
                </button>
              ) : null}
            </section>
          );
        })}
      </div>
      <PluginInstallDialog
        key={installItem?.id ?? 'none'}
        plugin={installItem}
        checking={catalog.loading}
        onCheck={checkInstall}
        onClose={() => setInstallTarget(null)}
        onUse={plugin => {
          setInstallTarget(null);
          onUsePlugin?.(plugin);
        }}
      />
    </div>
  );
}
