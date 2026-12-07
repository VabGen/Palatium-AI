import { ApiError, fetchHitlCard } from '../api/client';
import { t } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import type { FormatterTaskResult, HITLCardView } from '../types/contentDocument';

export function pendingHitlCards(cards: HITLCardView[] | null | undefined): HITLCardView[] {
  return (cards ?? []).filter(card => card.status === 'pending');
}

export function cardNeedsTokenRefresh(card: HITLCardView): boolean {
  return card.status === 'pending' && card.options.some(option => !option.action_token?.trim());
}

export async function hydratePendingHitlCards(
  cards: HITLCardView[],
  userId?: string | null,
  orgId?: string | null
): Promise<HITLCardView[]> {
  if (cards.length === 0) return cards;
  const refreshed = await Promise.all(
    cards.map(async card => {
      if (!cardNeedsTokenRefresh(card)) return card;
      try {
        return await fetchHitlCard(card.card_id, userId, orgId);
      } catch {
        return card;
      }
    })
  );
  const byId = new Map(refreshed.map(card => [card.card_id, card]));
  return cards.map(card => byId.get(card.card_id) ?? card);
}

/**
 * Human-readable HITL failure.
 *
 * Решение принимается по СТАТУСУ (`ApiError`), а не по подстроке в тексте: сервер
 * вправе вернуть `detail: "card expired"` без кода внутри, и тогда разбор по «410»
 * молча перестаёт работать. Отдельный текст на каждый код нужен потому, что
 * последствия у них разные: карточка уже отвечена, истекла или недоступна роли.
 */
export function formatHitlError(err: unknown): string {
  if (err instanceof ApiError) {
    switch (err.status) {
      case 403:
        return t('hitl.error.forbidden');
      case 409:
        return t('hitl.error.alreadyAnswered');
      case 410:
        return t('hitl.error.expired');
      default:
        return err.message.slice(0, 400);
    }
  }
  const message = err instanceof Error ? err.message : String(err);
  return message.slice(0, 400);
}

export type AssistantMessageFields = {
  document: FormatterTaskResult['output'];
  hitlCards: HITLCardView[];
  /**
   * Formatter task this answer came from. The export endpoint records it on the
   * generated attachment, so re-downloading the same answer updates one file row
   * instead of adding a duplicate (ADR-0040).
   */
  taskId: string | null;
  _requiresReview: boolean;
  _pendingReview: boolean;
  error?: string;
  status: FormatterTaskResult['status'];
};

export function fieldsFromFormatterResult(result: FormatterTaskResult): AssistantMessageFields {
  const hitlCards = pendingHitlCards(result.hitl_cards);
  const requiresReview = Boolean(result.requires_review);
  const hasHitl = hitlCards.length > 0;
  const document = result.output;
  const emptyFailure = document === null && !hasHitl;
  // A pending choice/review card is the turn outcome, and so is a document: never paint a
  // machine code under a usable answer. `result.error` is a *reason code* for the server
  // (logs, `last_error`, the repeat fuse) — `str(exc)` and English sentences used to ride
  // in it and showed up as a red line under a good Russian answer (F25).
  const error =
    hasHitl || document !== null
      ? undefined
      : humanizeFormatterError(result.error?.trim() || undefined) || t('msg.emptyResponse');
  return {
    document,
    hitlCards,
    taskId: result.task_id || null,
    _requiresReview: requiresReview,
    // Never a contentless "moderator" wait: HITL is cards on a draft, else it's a failure.
    _pendingReview: false,
    error,
    status: emptyFailure ? 'failure' : result.status,
  };
}

/**
 * Closed code → copy map for a turn that produced no answer.
 *
 * The server field is a machine code, not prose: unknown text is deliberately *not* shown
 * (it used to be passed through verbatim, so an internal message or an English sentence
 * became the answer body). A code we cannot speak falls back to the generic honest line.
 */
const MACHINE_CODE_COPY: Record<string, MessageKey> = {
  formatter_output_invalid: 'msg.formatterOutputInvalid',
  formatter_output_missing: 'msg.formatterOutputInvalid',
};

function humanizeFormatterError(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  const key = MACHINE_CODE_COPY[raw];
  return key ? t(key) : undefined;
}
