/**
 * Runtime-состояние виджета: контекст СЭД, идентификаторы запроса, локаль.
 *
 * Внешний store (а не React Context) выбран осознанно: контекст приходит из
 * imperative-кода — `CustomEvent` на `window` — то есть снаружи React-дерева.
 * `useSyncExternalStore` даёт корректную подписку без «мостов» через refs.
 *
 * Идентификаторы (`threadId`, standalone `userId`/`orgId`) живут в памяти:
 * storage запрещён (план §4.1, гейт «ноль storage под токен/тред»).
 */
import {
  chromeDisplayName,
  normalizeThreadId,
  preferredName,
  toBcp47,
  type SedContext,
} from '@palatium/contract';
import { setI18nLocale } from '../i18n';
import { getAuthToken, setAuthToken, setRuntimeMode, setSedToken, type RuntimeMode } from './auth';
import {
  clearSessionIdentity,
  getSessionIdentity,
  subscribeSessionIdentity,
} from './sessionIdentity';

/** Статус рукопожатия с host'ом. `pending` — ждём ответа, окно 500 мс (план §2.2). */
export type HostStatus = 'pending' | 'connected' | 'standalone';

export interface AssistantRuntime {
  readonly mode: RuntimeMode;
  readonly hostStatus: HostStatus;
  /** Контекст СЭД; `null` — host ещё не ответил или виджет запущен автономно. */
  readonly context: SedContext | null;
  /** `user.id` из контекста либо сгенерированный id standalone-сессии. */
  readonly userId: string;
  /** Tenant: `scope.tenantId` из контекста либо standalone-значение по умолчанию. */
  readonly orgId: string;
  /** Тред диалога в памяти сессии. */
  readonly threadId: string;
  /**
   * `true` — текущий `threadId` пришёл от host'а в контексте.
   *
   * Виджет объявляет тред событием `sed:thread-changed` только тогда, когда
   * создал его сам: сообщать host'у id, который он сам же и прислал, — лишний
   * трафик и ложное «сменился тред» в его обработчике.
   */
  readonly threadFromHost: boolean;
  /** BCP-47 для форматирования дат/чисел. */
  readonly locale: string;
  /**
   * Имя для chrome профиля (сайдбар / settings).
   *
   * Только после ADR 0031 exchange (авторизованный SED). Без сессии — ``null``,
   * UI показывает «Профиль». Host/lab stub FIO не маскирует неавторизованного.
   * Greeting по-прежнему через ``preferredName`` / ``firstName`` в контракте.
   */
  readonly userName: string | null;
  /** Object URL SED-аватара после authenticated fetch; иначе ``null`` → initials. */
  readonly userAvatarUrl: string | null;
  /** Панель развёрнута. Лончер показывается при `false` (см. `widget.css`). */
  readonly panelOpen: boolean;
}

/**
 * `ru-RU` — «страховка» в двух разных случаях, и оба ведут к языку host'а:
 *
 * 1. Контекст есть, но `localization` не отображается в BCP-47 (`GE`): СЭД сам
 *    рендерит для него RU (`frontend/gtb/src/i18n.js`, `fallbackLng: RUS_LANGUAGE`),
 *    и виджет обязан показать тот же язык. Язык браузера здесь — не аргумент:
 *    внутри чужой страницы он чужой и разъехался бы с интерфейсом вокруг (`§5 п.3`).
 * 2. Контекста нет вовсе и браузер не сообщил язык (standalone/dev).
 */
const FALLBACK_LOCALE = 'ru-RU';
const STANDALONE_ORG = 'org-default';

function randomId(prefix: string): string {
  return `${prefix}-${crypto.randomUUID()}`;
}

interface MutableState {
  mode: RuntimeMode;
  hostStatus: HostStatus;
  context: SedContext | null;
  threadId: string;
  /** Текущий тред создан host'ом (см. `AssistantRuntime.threadFromHost`). */
  threadFromHost: boolean;
  standaloneUserId: string;
  orgId: string;
  /** Явный `lang`-атрибут элемента — приоритетнее локализации из контекста. */
  langOverride: string | null;
  panelOpen: boolean;
}

const state: MutableState = {
  mode: 'standalone',
  hostStatus: 'pending',
  context: null,
  threadId: randomId('thread'),
  threadFromHost: false,
  standaloneUserId: randomId('user'),
  orgId: STANDALONE_ORG,
  langOverride: null,
  panelOpen: true,
};

const listeners = new Set<() => void>();

function resolveLocale(): string {
  if (state.langOverride) return state.langOverride;
  const localization = state.context?.user.localization;
  // Host ДАЛ локализацию — значит язык интерфейса известен ему; браузер не спрашиваем.
  if (localization !== undefined) return toBcp47(localization) ?? FALLBACK_LOCALE;
  return navigator.language || FALLBACK_LOCALE;
}

/**
 * ADR 0031: after edms-exchange, SED ``/me`` userinfo is chrome SoT.
 * Without exchange identity the sidebar stays «Профиль» — never paint host/lab
 * stub FIO (standalone MOCK «Петров») as if the user were signed in.
 * Host may still send a lab stub whose id ≠ me.id; that must not mask exchange
 * FIO/avatar or clear the session as an «actor switch».
 */
function resolveUserName(context: SedContext | null): string | null {
  const session = getSessionIdentity();
  if (session === null) return null;
  const fromExchange = session.displayName?.trim() || null;
  if (fromExchange) return fromExchange;
  // Exchange ran but omitted displayName: host FIO only for the same actor.
  const hostId = context?.user.id?.trim() ?? '';
  if (hostId && hostId === session.userId) {
    return chromeDisplayName(context?.user) ?? preferredName(context?.user);
  }
  return null;
}

function buildSnapshot(): AssistantRuntime {
  const context = state.context;
  const session = getSessionIdentity();
  return {
    mode: state.mode,
    hostStatus: state.hostStatus,
    context,
    // Prefer exchange actor ids when present (host stub must not win).
    userId: session?.userId ?? context?.user.id ?? state.standaloneUserId,
    orgId: session?.orgId ?? context?.scope.tenantId ?? state.orgId,
    threadId: state.threadId,
    threadFromHost: state.threadFromHost,
    locale: resolveLocale(),
    userName: resolveUserName(context),
    userAvatarUrl: session?.avatarObjectUrl ?? null,
    panelOpen: state.panelOpen,
  };
}

let snapshot: AssistantRuntime = buildSnapshot();

function publish(): void {
  snapshot = buildSnapshot();
  // Локаль — источник и для форматирования чисел, и для словарей: держим их вместе,
  // чтобы `t()` вне React (client.ts) не расходился с UI.
  setI18nLocale(snapshot.locale);
  for (const listener of [...listeners]) listener();
}

export function subscribeRuntime(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Exchange identity updates must refresh the same snapshot as host context. */
subscribeSessionIdentity(() => {
  publish();
});

/** Стабильная ссылка между изменениями — требование `useSyncExternalStore`. */
export function getRuntimeSnapshot(): AssistantRuntime {
  return snapshot;
}

/** Актуализирует словари при инициализации модуля (до первого `publish`). */
setI18nLocale(snapshot.locale);

/** Принимает контекст от host'а: обновляет состояние и переводит виджет в host-режим. */
export function applyHostContext(context: SedContext): void {
  const hostUserId = context.user.id?.trim() ?? '';
  const priorHostUserId = state.context?.user.id?.trim() ?? '';
  // Real account switch = host user.id changed (Канцлер login switch), not
  // exchange me.id ≠ lab MOCK user.id.
  const actorSwitched =
    hostUserId.length > 0 && priorHostUserId.length > 0 && hostUserId !== priorHostUserId;

  // Account switch (same tab): drop prior Palatium JWT + chrome before re-exchange.
  // Server fence (sed_actor_mismatch) is the backstop when host omits a new user.id.
  if (actorSwitched) {
    setAuthToken(null);
    clearSessionIdentity();
    // New actor must not keep the previous user's open thread id.
    state.threadId = randomId('thread');
    state.threadFromHost = false;
  }

  state.context = context;
  state.hostStatus = 'connected';
  state.mode = 'host';
  state.orgId = context.scope.tenantId;
  setRuntimeMode('host');
  // ADR 0031: sedToken → exchange (async); legacy/mock host may send Palatium token only.
  const sed = typeof context.sedToken === 'string' ? context.sedToken.trim() : '';
  const palatium = typeof context.token === 'string' ? context.token.trim() : '';
  if (sed.length > 0) {
    setSedToken(sed);
    void import('../api/client')
      .then(({ exchangeEdmsToken }) =>
        exchangeEdmsToken(sed, {
          // Primary exchange after actor switch — never fence with the previous sub.
          accessToken: actorSwitched ? null : getAuthToken(),
        })
      )
      .catch((err: unknown) => {
        // Chrome FIO/avatar come from exchange userinfo — silent drop leaves «Профиль».
        console.warn('[palatium] edms-exchange failed; profile chrome stays host/fallback', err);
      });
  } else if (palatium.length > 0) {
    setAuthToken(palatium);
  }
  adoptHostThread(context.threadId);
  publish();
}

/**
 * Продолжает тред, который host уже ведёт (перезагрузка страницы СЭД).
 *
 * Контекст без `threadId` тред НЕ сбрасывает: host вправе слать его часто (смена
 * документа, перерисовка) и не обязан каждый раз повторять тред. Сброс — только
 * явный «Новый диалог» (`startNewThread`).
 */
function adoptHostThread(threadId: SedContext['threadId']): void {
  const next = normalizeThreadId(threadId);
  if (next === null) return;
  state.threadId = next;
  state.threadFromHost = true;
}

/** Host не ответил в отведённое окно — виджет работает автономно (ограниченный функционал). */
export function markStandalone(): void {
  if (state.hostStatus !== 'pending') return;
  state.hostStatus = 'standalone';
  publish();
}

/** Новый тред без перезагрузки страницы host'а. */
export function startNewThread(): void {
  state.threadId = randomId('thread');
  state.threadFromHost = false;
  publish();
}

/**
 * P1b: продолжить durable session с полки истории.
 * `threadFromHost=false` — виджет объявит id host'у (`sed:thread-changed`).
 */
export function switchThread(threadId: string): void {
  const next = normalizeThreadId(threadId);
  if (next === null || next === state.threadId) return;
  state.threadId = next;
  state.threadFromHost = false;
  publish();
}

/** `lang`-атрибут элемента: задаёт локаль форматирования поверх контекста. */
export function setLangOverride(lang: string | null): void {
  state.langOverride = lang && lang.trim().length > 0 ? lang.trim() : null;
  publish();
}

/** Развернуть/свернуть панель. Лончер и `[collapsed]` на хосте — производные. */
export function setPanelOpen(open: boolean): void {
  if (state.panelOpen === open) return;
  state.panelOpen = open;
  publish();
}
