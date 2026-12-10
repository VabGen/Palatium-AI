import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { IconSearch } from '../icons/kimiStroke';
import {
  FEATURED_PLUGIN_IDS,
  PLUGIN_CATEGORIES,
  PLUGIN_SECTION_VISIBLE,
  type PluginSectionId,
} from '../lib/pluginLayout';
import {
  canDisconnect,
  isActionDisabled,
  isUsable,
  pluginActionLabelKey,
  pluginStateBadgeKey,
  type PluginItem,
} from '../lib/pluginCatalog';
import { disconnectConnector, startConnectorConnect } from '../api/client';
import { usePluginCatalog } from '../lib/usePluginCatalog';
import { t } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import { KimiDialog } from './KimiDialog';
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
  const [disconnectTarget, setDisconnectTarget] = useState<PluginItem | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  /**
   * Ошибка входа видна на странице, а не только тостом: тост исчезает, а вернувшийся
   * из OAuth человеку нужен видимый «Повторить» рядом с карточкой.
   */
  const [connectError, setConnectError] = useState<{
    messageKey: MessageKey;
    pluginId: string | null;
  } | null>(null);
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
          ? catalog.items.filter(isUsable)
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

  const { reload: reloadCatalog } = catalog;

  /* Возврат от провайдера: сервер отвечает редиректом с машинным статусом. Тост +
     перечитывание каталога — и статус убирается из адреса, иначе F5 повторит его. */
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get('connector_status');
    if (!outcome) return;
    const connectorId = params.get('connector');
    params.delete('connector');
    params.delete('connector_status');
    const qs = params.toString();
    window.history.replaceState(
      null,
      '',
      `${window.location.pathname}${qs ? `?${qs}` : ''}${window.location.hash}`
    );
    if (outcome === 'connected') {
      setConnectError(null);
      toast.success(t('plugins.connect.connected'));
      reloadCatalog();
      return;
    }
    const messageKey: MessageKey =
      outcome === 'denied'
        ? 'plugins.connect.denied'
        : outcome === 'invalid'
          ? 'plugins.connect.invalid'
          : 'plugins.connect.failed';
    setConnectError({ messageKey, pluginId: connectorId });
    reloadCatalog();
  }, [reloadCatalog]);

  /** «Подключить» уходит на страницу согласия провайдера — токенов в браузере нет. */
  const connectPlugin = useCallback((plugin: PluginItem) => {
    setConnecting(true);
    setConnectError(null);
    startConnectorConnect(plugin.id)
      .then(({ authorize_url }) => {
        window.location.assign(authorize_url);
      })
      .catch(() => {
        setConnecting(false);
        setConnectError({ messageKey: 'plugins.connect.startFailed', pluginId: plugin.id });
      });
  }, []);

  /* «Повторить» возвращается ровно к той карточке, чей вход не удался; без id (старый
     редирект) остаётся закрыть сообщение — повторять наугад нельзя. */
  const retryConnect = useCallback(() => {
    const pluginId = connectError?.pluginId;
    if (!pluginId) return;
    const plugin = catalog.items.find(item => item.id === pluginId);
    if (plugin) connectPlugin(plugin);
  }, [catalog.items, connectError, connectPlugin]);

  /** «Отключить» сначала спрашивает: отзыв токена не отменяется кнопкой «Назад». */
  const confirmDisconnect = useCallback(() => {
    const plugin = disconnectTarget;
    if (!plugin) return;
    setDisconnecting(true);
    disconnectConnector(plugin.id)
      .then(() => {
        toast.success(t('plugins.disconnect.done', { name: plugin.name }));
        setDisconnectTarget(null);
        reloadCatalog();
      })
      .catch(() => toast.error(t('plugins.disconnect.failed')))
      .finally(() => setDisconnecting(false));
  }, [disconnectTarget, reloadCatalog]);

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
    /* Пять состояний, одно место: «Использовать» передаёт носитель в чат, «Недоступно»
       не нажимается вовсе, остальные три открывают диалог с точной причиной. */
    if (plugin.action === 'use') {
      onUsePlugin?.(plugin);
      return;
    }
    if (plugin.action === 'unavailable') return;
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

        {connectError ? (
          <div className="market-page__error" role="alert">
            <span className="market-page__error-text">{t(connectError.messageKey)}</span>
            {connectError.pluginId ? (
              <button type="button" className="market-page__error-action" onClick={retryConnect}>
                {t('plugins.retry')}
              </button>
            ) : null}
            <button
              type="button"
              className="market-page__error-dismiss"
              aria-label={t('plugins.dismiss')}
              onClick={() => setConnectError(null)}
            >
              ×
            </button>
          </div>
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
                {cards.map(plugin => {
                  const badge = pluginStateBadgeKey(plugin);
                  return (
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
                        <h3 className="market-card__title">
                          {plugin.name}
                          {badge ? (
                            <span className="market-card__badge">{t(badge)}</span>
                          ) : null}
                        </h3>
                        <p className="market-card__desc">{plugin.description}</p>
                        {/* Аккаунт виден на карточке, без открытия диалога: человек должен
                            узнавать, чей ящик подключён, не заходя внутрь. */}
                        {plugin.accountLabel ? (
                          <p className="market-card__account">
                            {t('plugins.account', { account: plugin.accountLabel })}
                          </p>
                        ) : null}
                        {/* Ключи развёртывания карточка не показывает никому: сервер уже
                            вырезал их для не-админа, а администратор найдёт их в диалоге.
                            Здесь остаётся одна честная причина. */}
                        {plugin.action === 'unavailable' ? (
                          <p className="market-card__note">
                            {plugin.connection === 'connected'
                              ? t('plugins.serverPending')
                              : t('plugins.adminOnly')}
                          </p>
                        ) : null}
                      </div>
                      <div className="market-card__actions">
                        <button
                          type="button"
                          className="market-card__cta"
                          onClick={() => handleAction(plugin)}
                          disabled={isActionDisabled(plugin)}
                          title={
                            isActionDisabled(plugin)
                              ? plugin.connection === 'connected'
                                ? t('plugins.serverPending')
                                : t('plugins.adminOnly')
                              : undefined
                          }
                        >
                          {t(pluginActionLabelKey(plugin))}
                        </button>
                        {canDisconnect(plugin) ? (
                          <button
                            type="button"
                            className="market-card__cta market-card__cta--quiet"
                            onClick={() => setDisconnectTarget(plugin)}
                          >
                            {t('plugins.disconnect')}
                          </button>
                        ) : null}
                      </div>
                    </article>
                  );
                })}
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
        connecting={connecting}
        onCheck={checkInstall}
        onConnect={connectPlugin}
        onClose={() => setInstallTarget(null)}
        onUse={plugin => {
          setInstallTarget(null);
          onUsePlugin?.(plugin);
        }}
      />
      {/* Подтверждение перед отключением: отзыв токена у провайдера — не то действие,
          которое стоит совершать одним случайным кликом. */}
      <KimiDialog
        open={disconnectTarget !== null}
        title={t('plugins.disconnect.title', { name: disconnectTarget?.name ?? '' })}
        description={t('plugins.disconnect.body')}
        closeLabel={t('plugins.disconnect.cancel')}
        onClose={() => setDisconnectTarget(null)}
        size="sm"
        footer={
          <>
            <button
              type="button"
              className="kimi-btn kimi-btn--ghost"
              onClick={() => setDisconnectTarget(null)}
            >
              {t('plugins.disconnect.cancel')}
            </button>
            <button
              type="button"
              className="kimi-btn kimi-btn--primary"
              onClick={confirmDisconnect}
              disabled={disconnecting}
              data-autofocus
            >
              {disconnecting ? t('plugins.disconnect.working') : t('plugins.disconnect.confirm')}
            </button>
          </>
        }
      >
        <p className="plugin-install__note">{t('plugins.disconnect.note')}</p>
      </KimiDialog>
    </div>
  );
}
