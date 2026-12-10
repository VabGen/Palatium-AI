import type {
  ContentBlock,
  ContentDocument,
  DialogTurnResponse,
  DocumentRevision,
  FormatterTaskResult,
  HITLCardView,
  HitlRespondResponse,
  HitlStepUpChallenge,
  ProjectSummary,
  SessionSummary,
} from '../types/contentDocument';
import { downloadFilename } from '../lib/downloadFilename';
import { isDocumentRevision } from '../lib/revision';
import { serverReasonCopy } from '../lib/serverReasons';
import { userFacingText } from '../lib/userFacingError';
import {
  getAuthToken,
  getRuntimeMode,
  getSedToken,
  requestHostTokenRefresh,
  setAuthToken,
} from '../runtime/auth';
import { t } from '../i18n';
import {
  adoptTraceIdFromResponse,
  beginTurnTraceId,
  getOrCreateTraceId,
  TRACE_HEADER,
} from '../lib/trace';
import { apiUrl } from '../runtime/endpoints';

/**
 * Клиентские лимиты, синхронизированные с Pydantic-схемой
 * `ClassifyIntentRequest` в `presentation/api/routers/intents.py`.
 * Если лимит в схеме изменится — обновить здесь.
 */
const MAX_INTENT_TEXT = 32_000;
const MAX_ATTACHMENTS = 5;
/** Mirrors ``MAX_ATTACHED_SKILLS`` in `domain/skills/attached.py` (stage 4 pins). */
const MAX_ATTACHED_SKILLS = 3;

/** Public-export для использования в UI (счётчик символов, disabled-состояние). */
export const INTENT_TEXT_LIMIT = MAX_INTENT_TEXT;
export const INTENT_ATTACHMENT_LIMIT = MAX_ATTACHMENTS;
export const INTENT_ATTACHED_SKILL_LIMIT = MAX_ATTACHED_SKILLS;

// ────────────────────────────────────────────────────────────────────────────
// Error humanization
// ────────────────────────────────────────────────────────────────────────────

type PydanticValidationError = {
  type?: string;
  loc?: (string | number)[];
  msg?: string;
  ctx?: { max_length?: number; min_length?: number };
};

/**
 * Новый (человекочитаемый) формат 422-ответа — см. `validation_error_handler`
 * в `presentation/app.py`. Поля: `field`, `code`, `message`.
 */
type ServerIssue = {
  field: string;
  code: string;
  message: string;
};

function isServerIssue(value: unknown): value is ServerIssue {
  if (typeof value !== 'object' || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.field === 'string' && typeof v.message === 'string';
}

/**
 * Преобразует одну ошибку Pydantic в короткое человекочитаемое сообщение.
 * FastAPI 422 возвращает массив таких объектов в `detail`.
 */
function humanizePydanticError(e: PydanticValidationError): string {
  const field = Array.isArray(e.loc) ? String(e.loc[e.loc.length - 1] ?? 'field') : 'field';

  switch (e.type) {
    case 'string_too_long': {
      const limit = e.ctx?.max_length ?? '?';
      return `«${field}»: максимум ${limit} символов`;
    }
    case 'string_too_short': {
      const min = e.ctx?.min_length ?? 1;
      return `«${field}»: минимум ${min} символ${min === 1 ? '' : 'а'}`;
    }
    case 'too_long': {
      const limit = e.ctx?.max_length ?? '?';
      return `«${field}»: максимум ${limit} элементов`;
    }
    case 'too_short': {
      const min = e.ctx?.min_length ?? 1;
      return `«${field}»: минимум ${min} элементов`;
    }
    case 'uuid_parsing':
      return `«${field}»: некорректный UUID`;
    case 'missing':
      return `«${field}»: обязательное поле`;
    case 'value_error':
      return `«${field}»: ${e.msg ?? 'некорректное значение'}`;
    default:
      return `«${field}»: ${e.msg ?? e.type ?? 'ошибка валидации'}`;
  }
}

/**
 * Human-readable failure text plus the machine reason, from one API response.
 *
 * Разбирает три случая:
 *  1. FastAPI HTTPException → `detail: "строка"` — возвращаем как есть.
 *  2. FastAPI RequestValidationError → `detail: [{...}]` — превращаем в «поле: сообщение; …».
 *  3. Всё остальное (не-JSON, пустое тело) — сырой текст, обрезанный до 300 символов.
 *
 * `code` — причина **только** из закрытого словаря сервера (`lib/serverReasons.ts`):
 * строка `detail`, которую каталог не знает, — это чья-то проза (прокси, WAF, старый
 * сервер), а не машинный факт, и выдавать её за наш код нельзя (F29).
 */
type ApiFailureBody = {
  readonly message: string;
  readonly code: string | null;
};

/** Machine reason of a refusal body, or `null` when the body carries prose/nothing. */
function reasonCode(detail: unknown): string | null {
  if (typeof detail === 'string') {
    const token = detail.trim();
    return token.length > 0 && serverReasonCopy(token) !== null ? token : null;
  }
  if (
    detail &&
    typeof detail === 'object' &&
    typeof (detail as { code?: unknown }).code === 'string'
  ) {
    const token = (detail as { code: string }).code.trim();
    return token.length > 0 ? token : null;
  }
  return null;
}

async function errorBody(res: Response): Promise<ApiFailureBody> {
  const raw = await res.text();

  try {
    const parsed = JSON.parse(raw) as { detail?: unknown };
    const code = reasonCode(parsed.detail);

    // Случай 1: HTTPException(detail="...")
    if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
      // F27: a known machine reason gets catalog copy. Неизвестный detail остаётся
      // серверным текстом, но только если это не служебный идентификатор: иначе
      // пользователь читает `sedToken`/`localStorage` вместо причины (055).
      return {
        message:
          serverReasonCopy(parsed.detail) ??
          userFacingText(parsed.detail, t('error.requestFailed')),
        code,
      };
    }

    // Случай 2: RequestValidationError(detail=[{...}])
    if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
      const all = parsed.detail as unknown[];
      const head = all.slice(0, 3).map(item => {
        // Новый формат (validation_error_handler в app.py) — message готов.
        if (isServerIssue(item)) return userFacingText(item.message, t('error.requestFailed'));
        // Legacy-формат (raw Pydantic dump) — humanize на клиенте.
        return humanizePydanticError(item as PydanticValidationError);
      });
      const suffix = all.length > 3 ? ` (+${all.length - 3} ещё)` : '';
      return { message: head.join('; ') + suffix, code };
    }

    // Случай 3: detail — объект с message (кастомный handler)
    if (parsed.detail && typeof parsed.detail === 'object') {
      const obj = parsed.detail as { message?: string };
      if (typeof obj.message === 'string') {
        return { message: userFacingText(obj.message, t('error.requestFailed')), code };
      }
    }
  } catch {
    // Не JSON — не падаем, отдадим сырой текст
  }

  return { message: userFacingText(raw.slice(0, 300), t('error.requestFailed')), code: null };
}

/**
 * Ошибка API со СТАТУСОМ и машинной причиной, а не только с текстом.
 *
 * Текст ответа человекочитаем, но по нему нельзя принять решение: сервер может
 * отдать `detail: "card expired"` без кода 410 внутри, и разбор статуса по
 * подстроке «410» ломается на первом же изменении текста на сервере. Поэтому
 * статус едет отдельным полем, а решение о поведении принимается по нему.
 *
 * `code` — причина из закрытого словаря сервера, когда она есть. Решение «этот
 * отказ значит X» принимается по `code`, а не по одному статусу: за обратным
 * прокси `403` приходит и от WAF/CSRF, и тогда «сервер закрыл доступ к диалогу»
 * было бы ложью про чужую систему (F29).
 */
export class ApiError extends Error {
  readonly status: number;
  /** Machine reason (`session_access_denied`, …) or `null` for prose/non-catalog bodies. */
  readonly code: string | null;

  constructor(status: number, message: string, code: string | null = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

/** Единая точка превращения неуспешного ответа в ошибку со статусом и кодом. */
async function apiFailure(res: Response): Promise<ApiError> {
  const { message, code } = await errorBody(res);
  return new ApiError(res.status, message, code);
}

// ────────────────────────────────────────────────────────────────────────────
// Auth
// ────────────────────────────────────────────────────────────────────────────

/**
 * Lab-only mint via ``/auth/dev-token``.
 *
 * Allowed only when Vite ``import.meta.env.DEV`` (``npm run dev``) **and**
 * runtime mode is ``standalone``. Production builds (``preview`` / embed IIFE)
 * never mint — ADR 0031: host ``sedToken`` → ``edms-exchange`` only (020).
 */
function allowStandaloneDevMint(): boolean {
  return import.meta.env.DEV === true;
}

async function mintDevToken(userId: string, orgId?: string | null): Promise<string> {
  if (getRuntimeMode() !== 'standalone') {
    // Пользователю — формулировка каталога; режим запуска остаётся в консоли.
    console.warn('[palatium] dev-token mint refused: runtime mode is host, not standalone');
    throw new Error(t('error.devTokenDisabled'));
  }
  if (!allowStandaloneDevMint()) {
    console.warn('[palatium] dev-token mint refused: production build without an EDMS host');
    throw new Error(t('error.embedRequiresHost'));
  }
  const res = await fetch(apiUrl('/auth/dev-token'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', [TRACE_HEADER]: getOrCreateTraceId() },
    body: JSON.stringify({ user_id: userId, ...(orgId ? { org_id: orgId } : {}) }),
  });
  adoptTraceIdFromResponse(res.headers.get(TRACE_HEADER));
  if (!res.ok) throw await apiFailure(res);
  const { access_token } = (await res.json()) as { access_token: string };
  setAuthToken(access_token);
  return access_token;
}

export type ExchangeEdmsOptions = {
  /** Current Palatium JWT for actor fence on re-exchange (I2a). */
  accessToken?: string | null;
  /** Optional SED tokenId detector vs me.id. */
  tokenId?: string | null;
  /**
   * When true (default), ``sed_actor_mismatch`` clears the prior Palatium session
   * and retries once as a primary exchange (account switch in the same tab).
   */
  retryOnActorMismatch?: boolean;
};

/**
 * Статусы, при которых host-refresh токена не запрашивается (I2a).
 *
 * 403/429/502 — жёсткий стоп: обмен отклонили, ограничили по частоте или упал
 * шлюз, поэтому просить у host ещё один SED token — значит повторить тот же
 * отказ. Экспортируется: `tests/unit/exchange-backoff.test.ts` (I2a) проверяет
 * именно этот список, а не поведение сетевого слоя.
 */
export function isExchangeStopStatus(status: number): boolean {
  return status === 403 || status === 429 || status === 502;
}

function exchangeErrorCode(rawBody: string): string | null {
  try {
    const parsed = JSON.parse(rawBody) as { detail?: { code?: unknown } | string };
    if (
      parsed.detail &&
      typeof parsed.detail === 'object' &&
      typeof parsed.detail.code === 'string'
    ) {
      const code = parsed.detail.code.trim();
      return code.length > 0 ? code : null;
    }
  } catch {
    /* non-JSON body */
  }
  return null;
}

/**
 * ADR 0031: Канцлер access → Palatium JWT + server-bound SED bearer.
 * Public relative to Palatium auth; Authorization is the SED bearer.
 */
export type EdmsExchangeUserinfo = {
  id: string;
  orgId: string;
  firstName?: string | null;
  lastName?: string | null;
  middleName?: string | null;
  displayName?: string | null;
  avatarUrl?: string | null;
  phone?: string | null;
  email?: string | null;
  extensionNumber?: string | null;
  officeRoom?: string | null;
  department?: string | null;
  post?: string | null;
  fullPostName?: string | null;
};

async function fetchSessionAvatarBlob(path: string): Promise<Blob | null> {
  const token = getAuthToken();
  if (!token) return null;
  // Exchange returns ``/api/auth/edms-me-avatar``; ``apiUrl`` already prefixes ``/api``.
  const relative = path.replace(/^\/api(?=\/)/, '') || '/auth/edms-me-avatar';
  const res = await fetch(apiUrl(relative), {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
      [TRACE_HEADER]: getOrCreateTraceId(),
    },
  });
  adoptTraceIdFromResponse(res.headers.get(TRACE_HEADER));
  if (!res.ok) return null;
  const blob = await res.blob();
  return blob.size > 0 ? blob : null;
}

export async function exchangeEdmsToken(
  sedBearer: string,
  options: ExchangeEdmsOptions = {}
): Promise<string> {
  const cleaned = sedBearer.trim();
  if (!cleaned) {
    throw new Error(t('error.noToken'));
  }
  const prior = options.accessToken?.trim() || getAuthToken();
  const tokenId = options.tokenId?.trim() || null;
  const allowActorRetry = options.retryOnActorMismatch !== false;
  const body: Record<string, string> = {};
  if (prior) body.accessToken = prior;
  if (tokenId) body.tokenId = tokenId;
  const res = await fetch(apiUrl('/auth/edms-exchange'), {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${cleaned}`,
      'Content-Type': 'application/json',
      [TRACE_HEADER]: getOrCreateTraceId(),
    },
    body: JSON.stringify(body),
  });
  adoptTraceIdFromResponse(res.headers.get(TRACE_HEADER));
  if (!res.ok) {
    const raw = await res.text();
    const code = exchangeErrorCode(raw);
    // Same-tab account switch: fence blocks re-exchange with previous sub → primary mint.
    if (allowActorRetry && prior && res.status === 403 && code === 'sed_actor_mismatch') {
      setAuthToken(null);
      const { clearSessionIdentity } = await import('../runtime/sessionIdentity');
      clearSessionIdentity();
      return exchangeEdmsToken(cleaned, {
        accessToken: null,
        tokenId,
        retryOnActorMismatch: false,
      });
    }
    let message = raw.slice(0, 300) || `HTTP ${res.status}`;
    try {
      const parsed = JSON.parse(raw) as { detail?: unknown };
      if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
        message = serverReasonCopy(parsed.detail) ?? parsed.detail;
      } else if (parsed.detail && typeof parsed.detail === 'object') {
        const obj = parsed.detail as { message?: string };
        if (typeof obj.message === 'string' && obj.message.trim()) message = obj.message;
      }
    } catch {
      /* keep slice */
    }
    throw new ApiError(res.status, message, code);
  }
  const payload = (await res.json()) as {
    access_token: string;
    user?: EdmsExchangeUserinfo;
  };
  const palatium = payload.access_token?.trim() ?? '';
  if (!palatium) throw new Error(t('error.noToken'));
  setAuthToken(palatium);
  resetHostRefreshAttempts();
  const exchangeUser = payload.user;
  if (exchangeUser?.id && exchangeUser.orgId) {
    const { applyExchangeUserinfo } = await import('../runtime/sessionIdentity');
    await applyExchangeUserinfo(exchangeUser, fetchSessionAvatarBlob);
  }
  return palatium;
}

/**
 * Один «вылет» за токеном при параллельных запросах.
 *
 * Эффекты виджета (сокет сессии, гидратация истории) стартуют одновременно, а в dev
 * React вызывает их дважды, — без дедупликации это 5–6 одинаковых выпусков токена
 * на старте. Хост-режим дедуплицируется в `runtime/auth` (`pendingRefresh`); здесь
 * тот же приём, чтобы обе ветки велись одинаково.
 */
let pendingMint: Promise<string> | null = null;
let pendingExchange: Promise<string> | null = null;
/** Host refresh attempts for one 401 streak (I2a: max 2, then stop). */
let hostRefreshAttempts = 0;
const MAX_HOST_REFRESH_ATTEMPTS = 2;

function resetHostRefreshAttempts(): void {
  hostRefreshAttempts = 0;
}

function mintDevTokenOnce(userId: string, orgId?: string | null): Promise<string> {
  if (pendingMint) return pendingMint;
  const minted = mintDevToken(userId, orgId).finally(() => {
    pendingMint = null;
  });
  pendingMint = minted;
  return minted;
}

function exchangeEdmsTokenOnce(sedBearer: string): Promise<string> {
  if (pendingExchange) return pendingExchange;
  const exchanged = exchangeEdmsToken(sedBearer).finally(() => {
    pendingExchange = null;
  });
  pendingExchange = exchanged;
  return exchanged;
}

function refreshBackoffMs(attempt: number): number {
  const base = attempt <= 1 ? 1000 : 2000;
  const jitter = Math.floor(Math.random() * 250);
  return base + jitter;
}

async function hostRefreshWithBackoff(): Promise<string> {
  if (hostRefreshAttempts >= MAX_HOST_REFRESH_ATTEMPTS) {
    throw new ApiError(401, t('error.noToken'));
  }
  hostRefreshAttempts += 1;
  const attempt = hostRefreshAttempts;
  if (attempt > 1) {
    await new Promise(r => setTimeout(r, refreshBackoffMs(attempt)));
  }
  return requestHostTokenRefresh();
}

/**
 * Возвращает действующий Palatium access token.
 *
 * - lab standalone (``import.meta.env.DEV``): ``/auth/dev-token``;
 * - production/preview standalone: отказ — нужен host ``sedToken``;
 * - host + sedToken: `POST /api/auth/edms-exchange`;
 * - host refresh: `sed:auth-token-requested` → host `sedToken` → exchange → `setAuthToken`.
 */
export async function ensureAccessToken(
  userId?: string | null,
  orgId?: string | null,
  forceRefresh = false
): Promise<string> {
  const existing = getAuthToken();
  if (existing && !forceRefresh) return existing;

  if (getRuntimeMode() === 'standalone') {
    if (!allowStandaloneDevMint()) {
      console.warn('[palatium] no token: production build without an EDMS host');
      throw new Error(t('error.embedRequiresHost'));
    }
    if (!userId) {
      console.warn('[palatium] no token: standalone lab call without a user id');
      throw new Error(t('error.noToken'));
    }
    return mintDevTokenOnce(userId, orgId);
  }

  if (!forceRefresh) {
    const sed = getSedToken();
    if (sed) {
      try {
        return await exchangeEdmsTokenOnce(sed);
      } catch (err) {
        if (err instanceof ApiError && isExchangeStopStatus(err.status)) {
          throw err;
        }
        throw err;
      }
    }
  }

  return hostRefreshWithBackoff();
}

async function fetchWithAuth(
  input: string,
  init: RequestInit = {},
  userId?: string | null,
  orgId?: string | null,
  retries = 2,
  options: { rawBody?: boolean } = {}
): Promise<Response> {
  const token = await ensureAccessToken(userId, orgId);

  const headers = new Headers(init.headers);
  // A raw body (attachment bytes) keeps the media type set by the caller; forcing
  // application/json here would mislabel the payload and the store would reject it.
  if (!options.rawBody) headers.set('Content-Type', 'application/json');
  headers.set('Authorization', `Bearer ${token}`);
  headers.set(TRACE_HEADER, getOrCreateTraceId());

  /** Сеть и 5xx — единственное, что ретраится; ошибка refresh уходит наружу сразу. */
  const fetchWithRetry = async (url: string): Promise<Response> => {
    // Последняя 5xx сохраняется целиком: после исчерпания повторов пользователю
    // нужна ПРИЧИНА (текст ответа сервера), а не безадресное «запрос не выполнен».
    let lastFailure: ApiError | null = null;
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        const res = await fetch(url, { ...init, headers });
        adoptTraceIdFromResponse(res.headers.get(TRACE_HEADER));
        headers.set(TRACE_HEADER, getOrCreateTraceId());
        if (res.ok || res.status < 500) return res;
        lastFailure = await apiFailure(res);
      } catch (err) {
        if (init.signal?.aborted) {
          throw err instanceof Error ? err : new DOMException('Aborted', 'AbortError');
        }
        if (attempt === retries) {
          throw err instanceof Error ? err : new Error(t('error.requestFailed'));
        }
      }
      if (attempt < retries) await new Promise(r => setTimeout(r, 300 * (attempt + 1)));
    }
    throw lastFailure ?? new Error(t('error.requestFailed'));
  };

  // Адрес считает одна функция на весь виджет: абсолютный `input` (presigned-URL
  // объектного хранилища) возвращается как есть, остальное — от базы сборки.
  const url = apiUrl(input);
  const response = await fetchWithRetry(url);
  if (isExchangeStopStatus(response.status)) return response;
  if (response.status === 429) return response;
  if (response.status !== 401) return response;

  // I2a: at most MAX_HOST_REFRESH_ATTEMPTS host refreshes with backoff; stop codes never refresh.
  try {
    const refreshed = await ensureAccessToken(userId, orgId, true);
    headers.set('Authorization', `Bearer ${refreshed}`);
    return fetchWithRetry(url);
  } catch (err) {
    if (err instanceof ApiError && isExchangeStopStatus(err.status)) {
      throw err;
    }
    throw err;
  }
}

// ────────────────────────────────────────────────────────────────────────────
// Feedback
// ────────────────────────────────────────────────────────────────────────────

export async function sendFeedback(
  messageId: string,
  feedbackType: 'like' | 'dislike' | 'clear',
  userId?: string | null,
  orgId?: string | null,
  threadId?: string | null
): Promise<void> {
  const res = await fetchWithAuth(
    '/feedback',
    {
      method: 'POST',
      body: JSON.stringify({
        message_id: messageId,
        feedback: feedbackType,
        ...(threadId ? { thread_id: threadId } : {}),
        ...(orgId ? { org_id: orgId } : {}),
      }),
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
}

export type ThreadFeedbackRating = 'like' | 'dislike';

export async function fetchThreadFeedback(
  threadId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<Record<string, ThreadFeedbackRating>> {
  const res = await fetchWithAuth(
    `/feedback?thread_id=${encodeURIComponent(threadId)}`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  const body = (await res.json()) as {
    items?: Array<{ message_id: string; rating: ThreadFeedbackRating }>;
  };
  const map: Record<string, ThreadFeedbackRating> = {};
  for (const item of body.items ?? []) {
    if (item.message_id && (item.rating === 'like' || item.rating === 'dislike')) {
      map[item.message_id] = item.rating;
    }
  }
  return map;
}

// ────────────────────────────────────────────────────────────────────────────
// Intent processing
// ────────────────────────────────────────────────────────────────────────────

export async function processIntent(
  text: string,
  threadId: string,
  userId?: string | null,
  orgId?: string | null,
  attachmentIds: readonly string[] = [],
  composerMode?: string | null,
  /** W11: Settings «learn from chats» → API `use_memory` (default true). */
  useMemory: boolean = true,
  /** Stage 4: skills the user pinned to THIS ask (max 3). */
  attachedSkills: readonly string[] = []
): Promise<FormatterTaskResult> {
  // Клиентская валидация — не даём запросу уйти, если он гарантированно 422.
  if (text.length === 0) {
    throw new Error(t('error.emptyMessage'));
  }
  if (text.length > MAX_INTENT_TEXT) {
    throw new Error(t('error.messageTooLong', { used: text.length, limit: MAX_INTENT_TEXT }));
  }
  if (attachmentIds.length > MAX_ATTACHMENTS) {
    throw new Error(t('error.tooManyAttachments', { count: MAX_ATTACHMENTS }));
  }
  if (attachedSkills.length > MAX_ATTACHED_SKILLS) {
    throw new Error(t('error.tooManySkills', { count: MAX_ATTACHED_SKILLS }));
  }

  beginTurnTraceId();
  const res = await fetchWithAuth(
    '/intents/process',
    {
      method: 'POST',
      body: JSON.stringify({
        text,
        thread_id: threadId,
        ...(attachmentIds.length > 0 ? { attachment_ids: attachmentIds } : {}),
        ...(composerMode ? { composer_mode: composerMode } : {}),
        ...(attachedSkills.length > 0 ? { attached_skills: attachedSkills } : {}),
        use_memory: useMemory,
      }),
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export type ProcessStreamHopHandler = (node: string) => void;
export type ProcessStreamDeltaHandler = (delta: string, accumulated: string) => void;
/** Typed structured preview: one closed ``ContentDocument`` block, append-only. */
export type ProcessStreamBlockHandler = (index: number, block: ContentBlock) => void;

export type ProcessStreamHandlers = {
  onHop?: ProcessStreamHopHandler;
  /**
   * First status line of the turn: what was understood, before any worker or
   * content frame. Deterministic server copy (A5), not an answer — it must not
   * open the answer preview or the TTFT budget.
   */
  onLead?: (text: string) => void;
  /** Document title frame of the structured contract; arrives before the first block. */
  onDocumentTitle?: (title: string) => void;
  /** A closed typed block from the streamed document — render with ``BlockRenderer``. */
  onBlockDelta?: ProcessStreamBlockHandler;
  /** Formatter GFM tokens — primary pending UI preview (Hybrid Phase 1). */
  onTextDelta?: ProcessStreamDeltaHandler;
  /** Worker / fast-path prose; dual-emit during Formatter stream (fallback until clients migrate). */
  onAnswerDelta?: ProcessStreamDeltaHandler;
  /** Block diff of a revised answer, carried by the final `result` frame (W7b). */
  onRevision?: (revision: DocumentRevision) => void;
  /**
   * Declared form of the answer body, carried by the final `result` frame (C2b).
   * The artifact affordance reads it; absence means an older turn with no axis.
   */
  onResponseShape?: (shape: string) => void;
  /**
   * Continuity answer world for composer chrome (ADR 0032), same frame as `result`.
   * Absence means an older turn with no axis.
   */
  onAnswerSource?: (payload: {
    answerSource: string;
    clarifyAnswerSource: boolean;
    attachmentScope: string | null;
  }) => void;
  /** Abort in-flight SSE (unmount / new turn). */
  signal?: AbortSignal;
  /** Track P: composer mode pills / model dropdown → Intent floors. */
  composerMode?: string | null;
  /** W11: personalization / durable memory for this turn (Settings learnFromChats). */
  useMemory?: boolean;
  /** Stage 4: skills the composer pinned to this ask; never persisted past the turn. */
  attachedSkills?: readonly string[];
  /**
   * Typed ``auth_required`` frame (owner step 1.8): the SED link died mid-turn and the
   * client is about to refresh the host token and repeat the same turn id once.
   *
   * The callback exists so the surface can drop the failed draft before the replay:
   * the localized "reconnect" text of the failed attempt is not an answer and must not
   * stay on screen while the retry streams.
   */
  onAuthRequired?: (turnId: string) => void;
  /**
   * Turn id for the ONE idempotent replay after an `auth_required` frame (owner step 1.8).
   * Set by the healer itself, never by a caller: the retry must reuse the failed turn's
   * id so the server replaces that turn instead of appending a twin.
   */
  turnId?: string;
};

/**
 * Minimal structural check for a streamed block.
 *
 * The final ``result`` stays the source of truth (the document validates it); a
 * preview frame only needs to be renderable, and a malformed one is dropped rather
 * than crashing the turn.
 */
function isStreamContentBlock(value: unknown): value is ContentBlock {
  if (typeof value !== 'object' || value === null) return false;
  const type = (value as { type?: unknown }).type;
  return typeof type === 'string' && type.length > 0;
}

/**
 * SSE process path (P1.6): hop / answer_delta / text_delta then final FormatterTaskResult.
 * Falls back to non-streaming ``processIntent`` if the stream endpoint is unavailable.
 */
export async function processIntentStream(
  text: string,
  threadId: string,
  userId?: string | null,
  orgId?: string | null,
  attachmentIds: readonly string[] = [],
  onHopOrHandlers?: ProcessStreamHopHandler | ProcessStreamHandlers
): Promise<FormatterTaskResult> {
  const handlers: ProcessStreamHandlers =
    typeof onHopOrHandlers === 'function' ? { onHop: onHopOrHandlers } : (onHopOrHandlers ?? {});
  if (text.length === 0) {
    throw new Error(t('error.emptyMessage'));
  }
  if (text.length > MAX_INTENT_TEXT) {
    throw new Error(t('error.messageTooLong', { used: text.length, limit: MAX_INTENT_TEXT }));
  }
  if (attachmentIds.length > MAX_ATTACHMENTS) {
    throw new Error(t('error.tooManyAttachments', { count: MAX_ATTACHMENTS }));
  }
  const attachedSkills = handlers.attachedSkills ?? [];
  if (attachedSkills.length > MAX_ATTACHED_SKILLS) {
    throw new Error(t('error.tooManySkills', { count: MAX_ATTACHED_SKILLS }));
  }

  const signal = handlers.signal;
  if (signal?.aborted) {
    throw new DOMException('Aborted', 'AbortError');
  }

  beginTurnTraceId();
  // Retry остаётся дефолтным (2): цикл повторов срабатывает ДО первого SSE-кадра —
  // он видит только статус ответа и сеть. Поэтому 5xx/обрыв лечатся так же, как в
  // JSON-пути, а уже начатый стрим повтору не подвержен: тело читается ниже.
  const composerMode = handlers.composerMode ?? null;
  const useMemory = handlers.useMemory !== false;
  const res = await fetchWithAuth(
    '/intents/process/stream',
    {
      method: 'POST',
      body: JSON.stringify({
        text,
        thread_id: threadId,
        ...(handlers.turnId ? { turn_id: handlers.turnId } : {}),
        ...(attachmentIds.length > 0 ? { attachment_ids: attachmentIds } : {}),
        ...(composerMode ? { composer_mode: composerMode } : {}),
        ...(attachedSkills.length > 0 ? { attached_skills: attachedSkills } : {}),
        use_memory: useMemory,
      }),
      signal,
    },
    userId,
    orgId
  );
  if (res.status === 404 || res.status === 405) {
    return processIntent(
      text,
      threadId,
      userId,
      orgId,
      attachmentIds,
      composerMode,
      useMemory,
      attachedSkills
    );
  }
  if (!res.ok) throw await apiFailure(res);
  if (!res.body) {
    return processIntent(
      text,
      threadId,
      userId,
      orgId,
      attachmentIds,
      composerMode,
      useMemory,
      attachedSkills
    );
  }

  const reader = res.body.getReader();
  const onAbort = () => {
    void reader.cancel();
  };
  signal?.addEventListener('abort', onAbort, { once: true });
  const decoder = new TextDecoder();
  let buffer = '';
  let result: FormatterTaskResult | null = null;
  let streamError: string | null = null;
  let answerAccumulated = '';
  let textAccumulated = '';
  let hasTextDelta = false;
  /**
   * Turn id from the typed `auth_required` frame (owner step 1.8): the SED link is
   * fixable, so the widget re-exchanges the host token and repeats this turn ONCE under
   * the same id. Stop codes (403/429/502) never re-enter here — `fetchWithAuth` returns
   * them as responses, and the retry path does not swallow them.
   */
  let authRequiredTurnId: string | null = null;

  const flushBlock = (block: string) => {
    const lines = block.split('\n');
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const line of lines) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(dataLines.join('\n')) as Record<string, unknown>;
    } catch {
      return;
    }
    if (eventName === 'lead' && typeof payload.text === 'string') {
      // Status line, not an answer: it changes the waiting caption only, so it
      // must not set ``hasTextDelta`` or touch the answer accumulators.
      handlers.onLead?.(payload.text);
      return;
    }
    if (eventName === 'hop' && typeof payload.node === 'string') {
      handlers.onHop?.(payload.node);
      return;
    }
    if (eventName === 'document_title' && typeof payload.title === 'string') {
      handlers.onDocumentTitle?.(payload.title);
      return;
    }
    if (
      eventName === 'block_delta' &&
      typeof payload.index === 'number' &&
      isStreamContentBlock(payload.block)
    ) {
      handlers.onBlockDelta?.(payload.index, payload.block);
      return;
    }
    if (eventName === 'text_delta' && typeof payload.content === 'string') {
      hasTextDelta = true;
      textAccumulated += payload.content;
      handlers.onTextDelta?.(payload.content, textAccumulated);
      return;
    }
    if (eventName === 'answer_delta' && typeof payload.delta === 'string') {
      if (payload.replace === true) {
        answerAccumulated = '';
        // Worker→formatter replace for answer-only preview. Dual-emit after
        // text_delta must NOT wipe the markdown accumulator (emitter sends
        // text_delta then answer_delta+replace on the first Formatter chunk).
        if (!hasTextDelta) {
          textAccumulated = '';
        }
      }
      answerAccumulated += payload.delta;
      handlers.onAnswerDelta?.(payload.delta, answerAccumulated);
      return;
    }
    if (eventName === 'result' && payload.result && typeof payload.result === 'object') {
      // W7b: the live diff rides on the same frame as the final document; it is the
      // payload fact the persisted turn carries, not a second contract.
      if (isDocumentRevision(payload.revision)) {
        handlers.onRevision?.(payload.revision);
      }
      // C2b: the declared answer-body form is a turn fact too — a non-string frame
      // (older server) stays "no axis", never a guessed label.
      if (typeof payload.response_shape === 'string' && payload.response_shape.trim()) {
        handlers.onResponseShape?.(payload.response_shape.trim());
      }
      if (typeof payload.answer_source === 'string' && payload.answer_source.trim()) {
        handlers.onAnswerSource?.({
          answerSource: payload.answer_source.trim(),
          clarifyAnswerSource: payload.clarify_answer_source === true,
          attachmentScope:
            typeof payload.attachment_scope === 'string' && payload.attachment_scope.trim()
              ? payload.attachment_scope.trim()
              : null,
        });
      }
      result = payload.result as FormatterTaskResult;
      return;
    }
    if (eventName === 'done') {
      return;
    }
    if (eventName === 'auth_required') {
      // Typed, not prose: the answer already carries the localized "reconnect" copy;
      // this frame only says the retry is worth exactly one attempt and under which id.
      if (typeof payload.turn_id === 'string' && payload.turn_id.trim()) {
        authRequiredTurnId = payload.turn_id.trim();
        // Drop the failed draft now, not after the retry: the "reconnect" text of the
        // failed attempt must not stay on screen as if it were the answer.
        handlers.onAuthRequired?.(authRequiredTurnId);
      }
      return;
    }
    if (eventName === 'error') {
      // F27: a machine reason (`empty_turn_text`) is translated by the catalog; any other
      // detail is the server's own text, which this client has always surfaced as-is.
      const reason = typeof payload.detail === 'string' ? serverReasonCopy(payload.detail) : null;
      streamError =
        reason ??
        (typeof payload.detail === 'string'
          ? payload.detail
          : typeof payload.message === 'string'
            ? payload.message
            : t('error.requestFailed'));
    }
  };

  try {
    while (true) {
      if (signal?.aborted) {
        throw new DOMException('Aborted', 'AbortError');
      }
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split('\n\n');
      buffer = parts.pop() ?? '';
      for (const block of parts) {
        if (block.trim()) flushBlock(block);
      }
    }
    if (buffer.trim()) flushBlock(buffer);
  } finally {
    signal?.removeEventListener('abort', onAbort);
  }

  if (streamError) throw new Error(streamError);
  if (authRequiredTurnId !== null && handlers.turnId === undefined && !signal?.aborted) {
    // One replay, same turn id: the exchange must land before the request is repeated,
    // and a stop code from that exchange propagates instead of looping. This runs
    // BEFORE the missing-result check on purpose — the failed stream carries no result,
    // and throwing here is exactly what made the heal unreachable.
    await ensureAccessToken(userId, orgId, true);
    return processIntentStream(text, threadId, userId, orgId, attachmentIds, {
      ...handlers,
      turnId: authRequiredTurnId,
    });
  }
  if (!result) throw new Error(t('error.requestFailed'));
  return result;
}

// ────────────────────────────────────────────────────────────────────────────
// Attachments
// ────────────────────────────────────────────────────────────────────────────

/**
 * Attachment wire contracts (`presentation/api/routers/attachments.py`).
 * `upload_url` is a presigned PUT when the store has an HTTP surface of its own and
 * a `memory://…` placeholder when it does not — see `lib/attachments.ts` for the
 * strategy that picks the transport.
 */
export type AttachmentMode = 'attach' | 'index';

export type AttachmentStatus =
  | 'pending'
  | 'uploaded'
  | 'scanning'
  | 'ready'
  | 'quarantined'
  | 'rejected'
  | 'expired'
  | 'indexed';

export type AttachmentResponse = {
  attachment_id: string;
  thread_id: string | null;
  filename: string;
  mime_type: string;
  size_bytes: number;
  mode: AttachmentMode;
  /**
   * Who produced the bytes (ADR-0040). `generated` files were rendered by the server
   * from an answer; they are not uploads, so no intake chip ever existed for them.
   */
  origin?: AttachmentOrigin;
  /** `FormatterTaskResult.task_id` the file was rendered from (generated only). */
  source_task_id?: string | null;
  status: AttachmentStatus;
  page_count: number | null;
  rejection_reason: string | null;
  error: string | null;
  created_at: string;
  expires_at: string | null;
  project_id?: string | null;
  contains_pii?: boolean;
};

/** Mirror of `AttachmentOrigin` in `domain/attachments/types.py`. */
export type AttachmentOrigin = 'uploaded' | 'generated' | 'sandbox';

export type AttachmentListResponse = {
  thread_id: string;
  items: AttachmentResponse[];
};

export type AttachmentInitRequest = {
  thread_id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  mode?: AttachmentMode;
  expires_in_seconds?: number;
  project_id?: string;
};

export type AttachmentInitResponse = {
  attachment_id: string;
  upload_url: string;
  expires_at: string;
  mode: AttachmentMode;
};

export async function initAttachmentUpload(
  body: AttachmentInitRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentInitResponse> {
  const res = await fetchWithAuth(
    '/attachments/init',
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/**
 * PUT the bytes straight to the presigned URL.
 *
 * No bearer token and no trace header on purpose: this request is signed for the
 * object store, not for our API, and the signature does not cover Content-Type
 * (see `MinIOAdapter.presigned_put_url`), so the declared media type is sent as-is.
 *
 * The PUT is bounded by ``timeoutMs``: a public endpoint the browser cannot reach
 * (off-network object storage, a stale ``ATTACHMENTS_MINIO_PUBLIC_ENDPOINT``) would
 * otherwise leave the chip "uploading" until the OS TCP timeout. The caller treats
 * an abort like any other presign failure and re-sends through the API.
 */
export async function putAttachmentBytes(
  uploadUrl: string,
  body: Blob,
  contentType: string,
  timeoutMs = 15000
): Promise<void> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(uploadUrl, {
      method: 'PUT',
      body,
      headers: { 'Content-Type': contentType || 'application/octet-stream' },
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new Error(`Storage upload ${res.status}: ${(await res.text()).slice(0, 200)}`);
    }
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Send the bytes through the API instead of the store.
 *
 * Used when the presigned URL is not reachable from the browser (the in-process dev
 * store) or when object storage stays off the client network. The server applies the
 * same size cap and pipeline, so this is a transport choice, not a relaxed path.
 */
export async function uploadAttachmentViaApi(
  attachmentId: string,
  body: Blob,
  contentType: string,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/content`,
    { method: 'PUT', body, headers: { 'Content-Type': contentType } },
    userId,
    orgId,
    2,
    { rawBody: true }
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** Stage one resumable part (``POST …/chunks/{index}``); assemble with finalize. */
export async function putAttachmentChunk(
  attachmentId: string,
  chunkIndex: number,
  body: Blob,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/chunks/${chunkIndex}`,
    {
      method: 'POST',
      body,
      headers: { 'Content-Type': 'application/octet-stream' },
    },
    userId,
    orgId,
    2,
    { rawBody: true }
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** Concatenate staged parts into the attachment blob (then call ``/complete``). */
export async function finalizeAttachmentChunks(
  attachmentId: string,
  chunkCount: number,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/chunks/finalize`,
    { method: 'POST', body: JSON.stringify({ chunk_count: chunkCount }) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function completeAttachmentUpload(
  attachmentId: string,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<AttachmentResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/complete`,
    { method: 'POST', signal },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function fetchAttachment(
  attachmentId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/**
 * Every attachment the server has bound to this thread, newest first (ADR-0040).
 *
 * The rail used to be derived from message payloads, so a generated file or a file
 * uploaded in an earlier turn could be missing after a reload. The server owns the
 * list; the client only merges its in-flight chips on top.
 */
export async function fetchThreadAttachments(
  threadId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentListResponse> {
  const res = await fetchWithAuth(
    `/attachments?thread_id=${encodeURIComponent(threadId)}`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  const payload = (await res.json()) as AttachmentListResponse;
  return { thread_id: payload.thread_id, items: Array.isArray(payload.items) ? payload.items : [] };
}

export type AttachmentDownloadResponse = {
  attachment_id: string;
  download_url: string;
  filename: string;
  mime_type: string;
  expires_at: string;
  size_bytes: number;
};

export async function issueAttachmentDownload(
  attachmentId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentDownloadResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/download`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/**
 * Server projection of a stored document into the answer block union (Kimi rail parity).
 *
 * The pane paints Word/Excel/CSV/Markdown with the same renderer the answer body uses,
 * so no client-side DOCX/XLSX parser ships to the browser. ``415`` means "known file, no
 * projector" (PDF, archives) and the pane keeps its download affordance; ``422`` means
 * "type supported, bytes unreadable" — same fallback, different reason copy.
 */
export type AttachmentPreviewKind = 'document' | 'sheet' | 'text';

/** Machine codes for what the projection had to omit (mirror of `PreviewNote`). */
export type AttachmentPreviewNote =
  | 'images_omitted'
  | 'rows_truncated'
  | 'columns_truncated'
  | 'cells_truncated'
  | 'sheets_truncated'
  | 'blocks_truncated'
  | 'text_truncated';

export type AttachmentPreviewDocument = {
  schema_version: 1;
  kind: AttachmentPreviewKind;
  title: string | null;
  blocks: ContentBlock[];
  notes: AttachmentPreviewNote[];
};

export async function fetchAttachmentPreview(
  attachmentId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentPreviewDocument> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/preview`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  const payload = (await res.json()) as AttachmentPreviewDocument;
  return { ...payload, blocks: Array.isArray(payload.blocks) ? payload.blocks : [] };
}

/** Manager HITL path to re-admit injection-quarantined files with masked text (W5). */
export async function requestAttachmentIndex(
  attachmentId: string,
  body: { thread_id: string; document_title?: string },
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/index`,
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function requestAttachmentQuarantineRestore(
  attachmentId: string,
  body: { thread_id: string },
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/restore-request`,
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function requestAttachmentAnalysis(
  attachmentId: string,
  body: { thread_id: string; instruction: string },
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/analyze-request`,
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export type AttachmentConnectorSource = {
  id: string;
  kind: string;
  label: string;
  available: boolean;
  reason: string;
};

export async function listAttachmentConnectors(
  userId?: string | null,
  orgId?: string | null
): Promise<AttachmentConnectorSource[]> {
  const res = await fetchWithAuth('/attachments/connectors', { method: 'GET' }, userId, orgId);
  if (!res.ok) throw await apiFailure(res);
  const payload = (await res.json()) as { items?: AttachmentConnectorSource[] };
  return payload.items ?? [];
}

export async function requestAttachmentConnectorImport(
  connectorId: string,
  body: { thread_id: string; remote_ref: string; project_id?: string },
  userId?: string | null,
  orgId?: string | null
): Promise<void> {
  const res = await fetchWithAuth(
    `/attachments/connectors/${encodeURIComponent(connectorId)}/import`,
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
}

export async function deleteAttachment(
  attachmentId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<void> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}`,
    { method: 'DELETE' },
    userId,
    orgId
  );
  if (!res.ok && res.status !== 404) throw await apiFailure(res);
}

/** Where a cited quote sits inside the attachment text (W3b-2). */
export type CitationLocateOutcome =
  'declared_range' | 'quote_match' | 'ambiguous_quote' | 'quote_not_found' | 'no_text';

export type CitationLocateRequest = {
  /** Verbatim provider quote; sent in the body so it never reaches access logs. */
  quote: string;
  /** Provider hint only — the server verifies it against the quote before trusting it. */
  source_range?: [number, number] | null;
  anchor?: 'char_location' | 'page_location' | 'content_block_location' | 'url_only';
};

export type CitationLocateResponse = {
  attachment_id: string;
  filename: string;
  outcome: CitationLocateOutcome;
  /** Absolute offsets in the source, or null when nothing could be located. */
  start: number | null;
  end: number | null;
  window_start: number;
  window_end: number;
  text: string;
  total_chars: number;
  text_state: 'full' | 'masked';
};

export async function locateCitation(
  attachmentId: string,
  body: CitationLocateRequest,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<CitationLocateResponse> {
  const res = await fetchWithAuth(
    `/attachments/${encodeURIComponent(attachmentId)}/citation-locate`,
    { method: 'POST', body: JSON.stringify(body), signal },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

// ────────────────────────────────────────────────────────────────────────────
// Sessions / dialogs
// ────────────────────────────────────────────────────────────────────────────

export async function fetchDialogTurns(
  threadId: string,
  limit = 50,
  userId?: string | null,
  orgId?: string | null
): Promise<DialogTurnResponse[]> {
  const res = await fetchWithAuth(
    `/sessions/${encodeURIComponent(threadId)}/turns?limit=${limit}`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (res.status === 404) return [];
  if (!res.ok) throw await apiFailure(res);
  const json = (await res.json()) as { items: DialogTurnResponse[] };
  return json.items ?? [];
}

/** User Edit rewind — keep first ``keep`` turns, delete the rest (+ checkpoints). */
export async function truncateDialogTurns(
  threadId: string,
  keep: number,
  userId?: string | null,
  orgId?: string | null
): Promise<{ deleted: number; keep: number }> {
  const res = await fetchWithAuth(
    `/sessions/${encodeURIComponent(threadId)}/turns/truncate`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ keep }),
    },
    userId,
    orgId
  );
  // Soft-ok: older proxies / empty threads may 404 — local composer edit still proceeds.
  if (res.status === 404) return { deleted: 0, keep };
  if (!res.ok) throw await apiFailure(res);
  return res.json() as Promise<{ deleted: number; keep: number }>;
}

/** P1b: durable history shelf — sessions owned by the caller. */
export async function listSessions(
  limit = 24,
  offset = 0,
  userId?: string | null,
  orgId?: string | null,
  projectId?: string | null
): Promise<SessionSummary[]> {
  const qs = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (projectId?.trim()) qs.set('project_id', projectId.trim());
  const res = await fetchWithAuth(`/sessions/?${qs}`, { method: 'GET' }, userId, orgId);
  if (res.status === 404) return [];
  if (!res.ok) throw await apiFailure(res);
  const json = (await res.json()) as { items: SessionSummary[] };
  return json.items ?? [];
}

/** P2: pin or unpin a session to a durable project. */
export async function pinSession(
  threadId: string,
  projectId: string | null,
  userId?: string | null,
  orgId?: string | null
): Promise<SessionSummary> {
  const res = await fetchWithAuth(
    `/sessions/${encodeURIComponent(threadId)}`,
    { method: 'PATCH', body: JSON.stringify({ project_id: projectId }) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** Rename a session title (owner-scoped PATCH). */
export async function renameSession(
  threadId: string,
  title: string,
  userId?: string | null,
  orgId?: string | null
): Promise<SessionSummary> {
  const res = await fetchWithAuth(
    `/sessions/${encodeURIComponent(threadId)}`,
    { method: 'PATCH', body: JSON.stringify({ title }) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** Soft-delete: archive the session so it leaves the shelf. */
export async function archiveSession(
  threadId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<SessionSummary> {
  const res = await fetchWithAuth(
    `/sessions/${encodeURIComponent(threadId)}`,
    { method: 'PATCH', body: JSON.stringify({ status: 'archived' }) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** P2: list projects owned by the caller. */
export async function listProjects(
  limit = 50,
  offset = 0,
  userId?: string | null,
  orgId?: string | null
): Promise<ProjectSummary[]> {
  const qs = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const res = await fetchWithAuth(`/projects/?${qs}`, { method: 'GET' }, userId, orgId);
  if (res.status === 404) return [];
  if (!res.ok) throw await apiFailure(res);
  const json = (await res.json()) as { items: ProjectSummary[] };
  return json.items ?? [];
}

/** Agent Skills: one catalog card, exactly what the agent sees at level 1. */
export type SkillCardSummary = {
  name: string;
  description: string;
  version: string;
  has_reference: boolean;
  /** Declared area; null = the skill claims none (the UI must not invent one). */
  category: string | null;
  shapes: string[];
  /**
   * False once this user removed the skill: the card stays listed so it can be added
   * back, but the agent's catalog no longer includes it.
   */
  installed: boolean;
  /** `user` = this user authored it (stage 3b); `product` = shipped in the catalog. */
  origin?: 'product' | 'user';
};

export type SkillCatalogPage = {
  items: SkillCardSummary[];
  /** Size of the whole catalog, not of this page. */
  count: number;
  /** Canonical area order from the domain vocabulary. */
  categories: string[];
  /** What the server can turn into a draft; `max_files: 0` = drafting unavailable. */
  draft_limits: SkillDraftLimits;
};

/** Document → skill intake advertised by the server (derived from the wired parser). */
export type SkillDraftLimits = {
  max_files: number;
  max_file_bytes: number;
  /** Lowercase extensions without the dot, in display order. */
  extensions: string[];
};

/** One source document of a draft; a parse failure is reported per file. */
export type SkillDraftSource = {
  filename: string;
  chars: number;
  pages: number;
  truncated: boolean;
  error: string | null;
};

/** A ready-to-review skill folder. Drafting writes nothing (ADR-0035). */
export type SkillDraftPayload = {
  name: string;
  description: string;
  category: string;
  skill_md: string;
  reference_md: string;
  lint_ok: boolean;
  lint_errors: string[];
  sources: SkillDraftSource[];
  warnings: string[];
};

/** Agent Skills: one file of a skill folder (the detail view's file rail). */
export type SkillFileSummary = {
  /** POSIX path relative to the skill folder, e.g. `modules/phase-two.md`. */
  path: string;
  size: number;
};

/** Agent Skills: the body the agent loads on demand (reference.md or SKILL.md). */
export type SkillReferencePayload = {
  name: string;
  kind: string;
  content: string;
  truncated: boolean;
  /** File the body came from; the tree marks it as selected on open. */
  path: string;
  /** Every text file of the skill folder — a skill is a directory, not one document. */
  files: SkillFileSummary[];
};

/** Agent Skills: one file body from the skill folder (copy / download / preview). */
export type SkillFileContentPayload = {
  path: string;
  content: string;
  truncated: boolean;
};

/** Plugin catalog (ADR-0043 S3/S4.0/S4.1): what this deployment can actually run. */
export type PluginCredentialPayload = {
  key: string;
  purpose: string;
  kind: 'deployment' | 'account';
  secret: boolean;
};

/** Connector state the server derived from the caller's row; never `null` here. */
export type ConnectorConnectionState = 'not_connected' | 'connected' | 'expired';

/** What the card button does — decided on the server, mirrored for exhaustiveness. */
export type PluginAction = 'use' | 'sign_in' | 'connect_account' | 'reconnect' | 'unavailable';

type PluginCardCommon = {
  id: string;
  name: string;
  description: string;
  area: string;
  action: PluginAction;
  missing_credentials: PluginCredentialPayload[];
};

/**
 * Built-in document tool: `status: "installed"` and **no** `connection` /
 * `admin_configured` fields — there is nothing to connect, so `null` would only invite
 * the UI to ask "connected?" about PDF.
 */
export type BuiltinPluginCardPayload = PluginCardCommon & {
  kind: 'document_tool';
  status: 'installed';
};

/** External service connector: deployment client + the caller's own connection. */
export type ConnectorPluginCardPayload = PluginCardCommon & {
  kind: 'connector';
  provider: 'google' | 'microsoft' | '';
  /**
   * `true`/`false` — настроил ли администратор OAuth-клиент; `null` — администратор тут
   * ни при чём (ящик IMAP настраивает сам пользователь). `false` и `null` не
   * взаимозаменяемы: первое даёт «Недоступно», второе — форму подключения.
   */
  admin_configured: boolean | null;
  /**
   * Опубликован ли MCP-сервер инструмента. Отдельный факт от `admin_configured`:
   * клиент может быть настроен до появления сервера — вход тогда работает, а
   * «Использовать» ещё нет.
   */
  tools_ready: boolean;
  /** Связь **вызывающего** с коннектором. */
  connection: ConnectorConnectionState;
  /** "Аккаунт: user@gmail.com" — подпись из OIDC userinfo, не секрет. */
  account_label?: string | null;
  connected_at?: string | null;
  expires_at?: string | null;
  scopes?: string[];
  /** `not_configured` / `account_not_connected` / `session_expired` / `tool_not_published`. */
  reason?: string | null;
};

export type PluginCardPayload = BuiltinPluginCardPayload | ConnectorPluginCardPayload;

/**
 * Read the deployment's plugin catalog.
 *
 * The backend decides both facts — what this deployment configured and what the caller
 * allowed — so the page cannot offer a connector that has no client or no link. The mock
 * catalog this replaces showed Gmail installed while every send would have failed.
 */
export async function listPlugins(
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<PluginCardPayload[]> {
  const res = await fetchWithAuth('/plugins/', { method: 'GET', signal }, userId, orgId);
  if (!res.ok) throw await apiFailure(res);
  const json = (await res.json()) as { items?: PluginCardPayload[] };
  return json.items ?? [];
}

/**
 * Начать вход в коннектор: сервер вернёт URL согласия провайдера.
 *
 * Сам браузер уходит по этому адресу, поэтому токенов в ответе нет, а state и
 * PKCE-проверка живут на сервере. Cookie-привязка ставится тем же ответом.
 */
export async function startConnectorConnect(
  pluginId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<{ authorize_url: string }> {
  const res = await fetchWithAuth(
    `/connectors/${encodeURIComponent(pluginId)}/connect`,
    { method: 'POST' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as { authorize_url: string };
}

/**
 * Отключить аккаунт: сервер отзывает токен у провайдера (если тот это умеет), удаляет
 * связь и шифротекст. Идемпотентно.
 */
export async function disconnectConnector(
  pluginId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<{ disconnected: boolean }> {
  const res = await fetchWithAuth(
    `/connectors/${encodeURIComponent(pluginId)}/connection`,
    { method: 'DELETE' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as { disconnected: boolean };
}

/** Read the product skill catalog — the same list the agent routes over. */
export async function listSkills(
  limit = 50,
  offset = 0,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<SkillCatalogPage> {
  const qs = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const res = await fetchWithAuth(`/skills/?${qs}`, { method: 'GET', signal }, userId, orgId);
  if (!res.ok) throw await apiFailure(res);
  const json = (await res.json()) as Partial<SkillCatalogPage>;
  return {
    /* A server older than the install switch sends no flag: default to installed, the
       state in which the agent still routes over the skill. */
    items: (json.items ?? []).map(item => ({
      ...item,
      installed: item.installed ?? true,
      /* Older servers know only the shipped catalog; every card is a product skill. */
      origin: item.origin ?? 'product',
    })),
    count: json.count ?? json.items?.length ?? 0,
    categories: json.categories ?? [],
    /* Drafting is a server capability, not a UI assumption: no limits means no upload. */
    draft_limits: json.draft_limits ?? { max_files: 0, max_file_bytes: 0, extensions: [] },
  };
}

/**
 * Compose a skill draft from the user's own documents (`POST /api/skills/draft`).
 *
 * Nothing is written: the endpoint parses, quotes and lints, and the dialog shows the
 * result. No retries — a 50 MB re-upload is worse than one honest failure.
 */
export async function createSkillDraft(
  files: readonly File[],
  description: string,
  name?: string,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<SkillDraftPayload> {
  const body = new FormData();
  for (const file of files) body.append('files', file);
  body.append('description', description);
  if (name?.trim()) body.append('name', name.trim());
  const res = await fetchWithAuth(
    '/skills/draft',
    { method: 'POST', body, signal },
    userId,
    orgId,
    0,
    { rawBody: true }
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as SkillDraftPayload;
}

/**
 * Install (default) or remove one skill for this user; the agent's catalog follows.
 * Idempotent: repeating the same state is not an error.
 */
export async function setSkillInstalled(
  name: string,
  installed: boolean,
  userId?: string | null,
  orgId?: string | null
): Promise<{ name: string; installed: boolean }> {
  const res = await fetchWithAuth(
    `/skills/${encodeURIComponent(name)}/state`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ installed }),
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as { name: string; installed: boolean };
}

/** Body of "save this draft as my skill" — exactly the two files the user reviewed. */
export type SkillSavePayload = {
  name: string;
  description: string;
  category: string;
  skill_md: string;
  reference_md: string;
};

/**
 * Save a reviewed draft as the caller's own skill (`POST /api/skills/`).
 *
 * The server re-validates the frontmatter and lint before storing, so a name already
 * shipped by the product catalog comes back as 409 rather than shadowing it.
 */
export async function saveUserSkill(
  draft: SkillSavePayload,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<SkillCardSummary> {
  const res = await fetchWithAuth(
    '/skills/',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(draft),
      signal,
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as SkillCardSummary;
}

/**
 * Edit the caller's own skill (`PUT /api/skills/{name}`).
 *
 * Only rows the caller authored are writable: a shipped skill lives in a read-only image
 * and is product-wide, so the server answers 404 there. `reference_md` omitted keeps the
 * stored reference; an explicit empty string removes it.
 */
export async function updateUserSkill(
  name: string,
  skillMd: string,
  referenceMd: string | undefined,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<SkillCardSummary> {
  const body: { skill_md: string; reference_md?: string } = { skill_md: skillMd };
  if (referenceMd !== undefined) body.reference_md = referenceMd;
  const res = await fetchWithAuth(
    `/skills/${encodeURIComponent(name)}`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as SkillCardSummary;
}

/** Load one skill's body for the detail view; unknown names are a 404. */ export async function fetchSkillReference(
  name: string,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<SkillReferencePayload> {
  const res = await fetchWithAuth(
    `/skills/${encodeURIComponent(name)}`,
    { method: 'GET', signal },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  const json = (await res.json()) as SkillReferencePayload;
  return { ...json, files: json.files ?? [] };
}

/** Read one listed file of a skill folder; anything unlisted is a 404. */
export async function fetchSkillFile(
  name: string,
  filePath: string,
  userId?: string | null,
  orgId?: string | null,
  signal?: AbortSignal
): Promise<SkillFileContentPayload> {
  const encoded = filePath
    .split('/')
    .filter(Boolean)
    .map(segment => encodeURIComponent(segment))
    .join('/');
  const res = await fetchWithAuth(
    `/skills/${encodeURIComponent(name)}/files/${encoded}`,
    { method: 'GET', signal },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return (await res.json()) as SkillFileContentPayload;
}

/** P2: create a project folder. */
export async function createProject(
  title: string,
  userId?: string | null,
  orgId?: string | null
): Promise<ProjectSummary> {
  const res = await fetchWithAuth(
    '/projects/',
    { method: 'POST', body: JSON.stringify({ title }) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** P2: rename a project. */
export async function renameProject(
  projectId: string,
  title: string,
  userId?: string | null,
  orgId?: string | null
): Promise<ProjectSummary> {
  const res = await fetchWithAuth(
    `/projects/${encodeURIComponent(projectId)}`,
    { method: 'PATCH', body: JSON.stringify({ title }) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

/** P2: delete a project folder. */
export async function deleteProject(
  projectId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<void> {
  const res = await fetchWithAuth(
    `/projects/${encodeURIComponent(projectId)}`,
    { method: 'DELETE' },
    userId,
    orgId
  );
  if (res.status === 204 || res.status === 404) return;
  if (!res.ok) throw await apiFailure(res);
}

// ────────────────────────────────────────────────────────────────────────────
// HITL
// ────────────────────────────────────────────────────────────────────────────

export async function fetchHitlCard(
  cardId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    `/hitl/${encodeURIComponent(cardId)}`,
    { method: 'GET' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function fetchHitlStepUpChallenge(
  cardId: string,
  userId?: string | null,
  orgId?: string | null
): Promise<HitlStepUpChallenge> {
  const res = await fetchWithAuth(
    `/hitl/${encodeURIComponent(cardId)}/step-up-challenge`,
    { method: 'POST', body: '{}' },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function respondHitlCard(
  cardId: string,
  actionId: string,
  actionToken: string,
  idempotencyKey: string,
  userId?: string | null,
  orgId?: string | null,
  stepUpAssertion?: string | null,
  feedback?: string | null,
  actionIds?: string[] | null
): Promise<HitlRespondResponse> {
  const note = feedback?.trim();
  const multi = (actionIds ?? []).filter(Boolean);
  const res = await fetchWithAuth(
    `/hitl/${encodeURIComponent(cardId)}/respond`,
    {
      method: 'POST',
      body: JSON.stringify({
        action_id: actionId,
        action_token: actionToken,
        idempotency_key: idempotencyKey,
        ...(multi.length > 0 ? { action_ids: multi } : {}),
        ...(stepUpAssertion ? { step_up_assertion: stepUpAssertion } : {}),
        // Only a human's own words: an empty box must not send "" and pretend a reason.
        ...(note ? { feedback: note } : {}),
      }),
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

// ────────────────────────────────────────────────────────────────────────────
// Memory
// ────────────────────────────────────────────────────────────────────────────

export type MemorySaveRequest = {
  thread_id: string;
  text: string;
  entry_key: string;
  namespace_kind?: 'thread' | 'user' | 'org';
  scope_id?: string;
  memory_type?: 'preference' | 'fact' | 'incident' | 'episode';
  contains_pii?: boolean;
};

export type MemoryForgetRequest = {
  thread_id: string;
  entry_key: string;
  namespace_kind?: 'thread' | 'user' | 'org';
  scope_id?: string;
};

export type MemoryExtractRequest = {
  thread_id: string;
  extract_task_id?: string;
};

export type MemoryClearRequest = {
  thread_id: string;
};

export async function requestMemorySave(
  body: MemorySaveRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    '/memory/save',
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function requestMemoryForget(
  body: MemoryForgetRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    '/memory/forget',
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function requestMemoryExtract(
  body: MemoryExtractRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    '/memory/extract',
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export async function requestMemoryClear(
  body: MemoryClearRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    '/memory/clear',
    { method: 'DELETE', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

// ────────────────────────────────────────────────────────────────────────────
// Code execute (ADR 0029 — HITL-bound Python Run)
// ────────────────────────────────────────────────────────────────────────────

export type CodeExecuteRequest = {
  thread_id: string;
  source_text: string;
  attachment_ids?: string[];
};

export async function requestCodeExecute(
  body: CodeExecuteRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView> {
  const res = await fetchWithAuth(
    '/code-execute/run',
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

export type CodeExecuteRunResult = {
  task_id: string;
  job_id: string;
  outcome: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  document: ContentDocument;
};

/**
 * Run the fence right away (ADR 0045): the Run click is the consent, so the server
 * executes in the same isolated sandbox and returns the answer body — no approval card.
 */
export async function executeCode(
  body: CodeExecuteRequest,
  userId?: string | null,
  orgId?: string | null
): Promise<CodeExecuteRunResult> {
  const res = await fetchWithAuth(
    '/code-execute/execute',
    { method: 'POST', body: JSON.stringify(body) },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  return res.json();
}

// ────────────────────────────────────────────────────────────────────────────
// Documents
// ────────────────────────────────────────────────────────────────────────────

export type DocumentExportFormat = 'pdf' | 'docx' | 'xlsx';

/** Extra wire fields for one export request. */
export type DocumentExportOptions = {
  /**
   * `FormatterTaskResult.task_id` of the answer being exported. The server stores it
   * on the registered attachment, so re-downloading the same answer updates one row
   * instead of adding another (ADR-0040).
   */
  taskId?: string | null;
};

/** Download the typed answer as a file; PDF, DOCX and XLSX share one renderer server-side. */
export async function downloadDocument(
  doc: ContentDocument,
  threadId: string,
  format: DocumentExportFormat,
  userId?: string | null,
  orgId?: string | null,
  options: DocumentExportOptions = {}
): Promise<void> {
  const taskId = (options.taskId ?? '').trim();
  const res = await fetchWithAuth(
    `/documents/export/${format}`,
    {
      method: 'POST',
      body: JSON.stringify({
        thread_id: threadId,
        document: doc,
        ...(taskId ? { task_id: taskId } : {}),
      }),
    },
    userId,
    orgId
  );
  if (!res.ok) throw await apiFailure(res);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  // RFC 5987 (`filename*=`) wins: the ASCII branch degrades a Russian title to the default.
  a.download = downloadFilename(
    res.headers.get('Content-Disposition'),
    `palatium-answer.${format}`
  );
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export async function downloadDocumentPdf(
  doc: ContentDocument,
  threadId: string,
  userId?: string | null,
  orgId?: string | null,
  options: DocumentExportOptions = {}
): Promise<void> {
  return downloadDocument(doc, threadId, 'pdf', userId, orgId, options);
}

export async function downloadDocumentDocx(
  doc: ContentDocument,
  threadId: string,
  userId?: string | null,
  orgId?: string | null,
  options: DocumentExportOptions = {}
): Promise<void> {
  return downloadDocument(doc, threadId, 'docx', userId, orgId, options);
}

export async function downloadDocumentXlsx(
  doc: ContentDocument,
  threadId: string,
  userId?: string | null,
  orgId?: string | null,
  options: DocumentExportOptions = {}
): Promise<void> {
  return downloadDocument(doc, threadId, 'xlsx', userId, orgId, options);
}
