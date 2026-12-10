/**
 * Auth-состояние виджета — ТОЛЬКО в памяти модуля.
 *
 * Жёсткое требование безопасности (020, план §2.5): access token никогда не
 * попадает в localStorage / sessionStorage / cookie и не логируется. Модульная
 * переменная переживает ре-рендеры и перемещение элемента по DOM, но исчезает
 * при перезагрузке страницы — это ожидаемо: host выдаёт токен заново.
 *
 * ADR 0031: `sedToken` — Канцлер access (host); `token` — Palatium JWT после
 * exchange. Refresh waiters просыпаются только от Palatium `setAuthToken`.
 */
import { SED_EVENTS } from '@palatium/contract';
import { t } from '../i18n';

/** `host` — виджет внутри СЭД (токен даёт host). `standalone` — отдельная страница/разработка. */
export type RuntimeMode = 'host' | 'standalone';

/** Сколько ждём `sed:auth-token-refreshed` перед отказом. */
const REFRESH_TIMEOUT_MS = 5_000;

let token: string | null = null;
let sedToken: string | null = null;
let mode: RuntimeMode = 'standalone';
let pendingRefresh: Promise<string> | null = null;
const waiters = new Set<(value: string) => void>();

export function setRuntimeMode(next: RuntimeMode): void {
  mode = next;
}

export function getRuntimeMode(): RuntimeMode {
  return mode;
}

/**
 * Устанавливает Palatium access token в памяти. `null`/пустая строка очищают его.
 * Разбудившиеся ожидающие refresh получают новое значение.
 */
export function setAuthToken(next: string | null): void {
  const normalized = next?.trim() ?? '';
  token = normalized.length > 0 ? normalized : null;
  if (token === null) return;
  const pending = [...waiters];
  waiters.clear();
  for (const resolve of pending) resolve(token);
}

export function getAuthToken(): string | null {
  return token;
}

/** Канцлер access from host (never written to storage). */
export function setSedToken(next: string | null): void {
  const normalized = next?.trim() ?? '';
  sedToken = normalized.length > 0 ? normalized : null;
  scheduleSedProactiveRefresh();
}

/**
 * Доля срока жизни токена, после которой виджет сам просит host обновить Канцлер
 * access (080: упреждающее обновление, владелец — шаг 1.8).
 *
 * 80 %, а не 100 %: запрос из середины хода не должен совпасть с истечением. Порог —
 * доля, а не секунды: TTL задаёт СЭД, виджет его не назначает.
 */
const SED_REFRESH_AT_FRACTION = 0.8;

/** setTimeout держит int32 мс: длиннее ~24.8 суток таймер выстреливает сразу. */
const MAX_TIMER_DELAY_MS = 2_147_483_647;

let sedRefreshTimer: number | null = null;

/** `exp` из JWT без проверки подписи. Только срок жизни, не доверие к содержимому. */
function jwtExpiresAtMs(raw: string): number | null {
  const parts = raw.split('.');
  if (parts.length < 2) return null;
  const payload = parts[1];
  if (!payload) return null;
  try {
    const padded = payload.replace(/-/g, '+').replace(/_/g, '/').padEnd(Math.ceil(payload.length / 4) * 4, '=');
    const claims: unknown = JSON.parse(atob(padded));
    if (typeof claims !== 'object' || claims === null) return null;
    const exp = (claims as { exp?: unknown }).exp;
    return typeof exp === 'number' && Number.isFinite(exp) ? exp * 1000 : null;
  } catch {
    return null;
  }
}

function clearSedRefreshTimer(): void {
  if (sedRefreshTimer === null) return;
  window.clearTimeout(sedRefreshTimer);
  sedRefreshTimer = null;
}

/**
 * Ставит один таймер на ~80 % жизни текущего Канцлер-токена.
 *
 * Срабатывание — это тот же `sed:auth-token-requested`, что и при 401: host отвечает
 * `sed:auth-token-refreshed`, мост обменивает токен. Поэтому упреждение не вводит
 * второго пути обновления, а просто сдвигает существующий раньше срока.
 */
function scheduleSedProactiveRefresh(): void {
  clearSedRefreshTimer();
  if (sedToken === null) return;
  if (typeof window === 'undefined') return;
  const expiresAt = jwtExpiresAtMs(sedToken);
  if (expiresAt === null) return;
  const remaining = expiresAt - Date.now();
  if (remaining <= 0) return;
  const delay = Math.min(Math.floor(remaining * SED_REFRESH_AT_FRACTION), MAX_TIMER_DELAY_MS);
  sedRefreshTimer = window.setTimeout(() => {
    sedRefreshTimer = null;
    if (mode !== 'host' || sedToken === null) return;
    // Отказ виден при следующем запросе (тот же путь, что и 401): здесь только
    // просьба к host, без пользовательского текста и без цикла повторов.
    void requestHostTokenRefresh().catch(() => {
      /* ensureAccessToken surfaces the failure; stop codes do not re-request */
    });
  }, delay);
}

export function getSedToken(): string | null {
  return sedToken;
}

/**
 * Просит host обновить Канцлер token и ждёт, пока runtime получит Palatium JWT
 * (`setAuthToken` после exchange или legacy mock, который кладёт Palatium JWT сразу).
 *
 * Разрешено только в `host`-режиме: в standalone обновление — это mint dev-токена.
 * Параллельные вызовы разделяют один запрос (иначе шторм 401 породит шторм событий).
 */
export function requestHostTokenRefresh(): Promise<string> {
  if (mode !== 'host') {
    // Внутренний отказ: вне СЭД обновлять токен не у кого. Пользователю — та же
    // пользовательская формулировка, что и у неудавшегося обновления, а причина
    // (режим запуска) остаётся в консоли для разработчика.
    console.warn('[palatium] token refresh requested outside the EDMS host; mode=', mode);
    return Promise.reject(new Error(t('error.hostRefreshTimeout')));
  }
  if (pendingRefresh) return pendingRefresh;

  const guarded = new Promise<string>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      waiters.delete(waiter);
      // Событие и таймаут — диагностика, а не текст для человека.
      console.warn('[palatium] host token refresh timed out', {
        event: SED_EVENTS.TOKEN_REFRESHED,
        timeoutMs: REFRESH_TIMEOUT_MS,
      });
      reject(new Error(t('error.hostRefreshTimeout')));
    }, REFRESH_TIMEOUT_MS);

    const waiter = (value: string): void => {
      window.clearTimeout(timer);
      resolve(value);
    };

    waiters.add(waiter);
    window.dispatchEvent(new CustomEvent(SED_EVENTS.TOKEN_REQUESTED));
  }).finally(() => {
    pendingRefresh = null;
  });

  pendingRefresh = guarded;
  return guarded;
}
