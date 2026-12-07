import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { fetchHitlStepUpChallenge, respondHitlCard } from '../api/client';
import { formatHitlError } from '../lib/hitl';
import { formatDateTime, t } from '../i18n';
import { AttachmentFileIcon, attachmentFileKind } from '../icons/fileTypeIcons';
import { GlyphExclamation, GlyphSafe, GlyphTodo } from '../icons/kimiTokenGlyphs';
import { TokenIcon } from '../icons/TokenIcon';
import { iconForActionKind } from '../icons/semanticIcons';
import type {
  DocumentRevision,
  FormatterTaskResult,
  HITLCardPurpose,
  HITLCardView,
  HitlStepUpChallenge,
} from '../types/contentDocument';
import type { MessageKey } from '../i18n/messages';
import { InlineMarkdown } from './InlineMarkdown';

const HITL_STATUS_KEYS = {
  pending: 'hitl.status.pending',
  resolved: 'hitl.status.resolved',
  expired: 'hitl.status.expired',
  escalated: 'hitl.status.escalated',
  auto_rejected: 'hitl.status.auto_rejected',
  dead_letter: 'hitl.status.dead_letter',
} as const satisfies Record<HITLCardView['status'], MessageKey>;

const HITL_BUSY_KEYS = {
  user_choice: 'hitl.busy.choice',
  quality_review: 'hitl.busy.review',
  mcp_tool_approval: 'hitl.busy.tool',
} as const satisfies Record<HITLCardPurpose, MessageKey>;

function hitlStatusLabel(status: HITLCardView['status']): string {
  return t(HITL_STATUS_KEYS[status]);
}

/** Busy copy must match purpose: choice/reread is not a write (055 — no one-size «Saving»). */
function hitlBusyLabel(purpose: HITLCardPurpose | undefined, stepUpInFlight: boolean): string {
  if (stepUpInFlight) return t('hitl.stepUpConfirming');
  if (purpose && purpose in HITL_BUSY_KEYS) {
    return t(HITL_BUSY_KEYS[purpose]);
  }
  return t('hitl.busy.review');
}

/** Result of resolving one card: who was resolved, and the turn it produced (if any). */
export type HitlResolvedEvent = {
  card: HITLCardView;
  resumed?: FormatterTaskResult | null;
  revision?: DocumentRevision | null;
  /** Declared form of the resumed answer body (C2b) — same axis as the SSE frame. */
  responseShape?: string | null;
  /** Continuity answer world for composer chrome (ADR 0032). */
  answerSource?: string | null;
  clarifyAnswerSource?: boolean;
  attachmentScope?: string | null;
};

type HitlCardsProps = {
  cards: HITLCardView[];
  userId?: string | null;
  orgId?: string | null;
  onResolved: (event: HitlResolvedEvent) => void;
};

type PendingStepUp = {
  actionId: string;
  actionToken: string;
  challenge: HitlStepUpChallenge;
};

const STEP_UP_MESSAGE_TYPE = 'palatium.hitl.step_up';

function authorizeOrigin(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    return new URL(url).origin;
  } catch {
    return null;
  }
}

function openAuthorizeUrl(url: string): void {
  try {
    const target = new URL(url);
    target.searchParams.set('return_origin', window.location.origin);
    window.open(target.toString(), 'palatium-hitl-step-up', 'noopener,noreferrer');
  } catch {
    window.open(url, 'palatium-hitl-step-up', 'noopener,noreferrer');
  }
}

/**
 * Split a HITL body into paragraphs with content-derived keys.
 *
 * The paragraphs are static per card, but an index key still lets React reuse the wrong
 * ``<p>`` when a re-resolved card changes its body (084). Keys come from the text itself;
 * a repeated paragraph gets a numeric suffix so keys stay unique without positional identity.
 */
function bodyParagraphsOf(text: string): { key: string; text: string; quoted: boolean }[] {
  const seen = new Map<string, number>();
  let position = 0;
  return text.split('\n\n').map(value => {
    const occurrence = seen.get(value) ?? 0;
    seen.set(value, occurrence + 1);
    const paragraph = {
      key: occurrence === 0 ? value : `${value}#${occurrence}`,
      text: value,
      // Everything after the first paragraph renders as the quoted body.
      quoted: position > 0,
    };
    position += 1;
    return paragraph;
  });
}

export function HitlCards({ cards, userId, orgId, onResolved }: HitlCardsProps) {
  const pendingCards = cards.filter(card => card.status === 'pending');
  if (pendingCards.length === 0) return null;
  return (
    <div className="hitl-stack">
      {pendingCards.map(card => (
        <HitlCard
          key={card.card_id}
          card={card}
          userId={userId}
          orgId={orgId}
          onResolved={onResolved}
        />
      ))}
    </div>
  );
}

function HitlCard({
  card,
  userId,
  orgId,
  onResolved,
}: {
  card: HITLCardView;
  userId?: string | null;
  orgId?: string | null;
  onResolved: (event: HitlResolvedEvent) => void;
}) {
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [local, setLocal] = useState(card);
  const [stepUpPending, setStepUpPending] = useState<PendingStepUp | null>(null);
  const [stepUpAssertion, setStepUpAssertion] = useState('');
  // «Переработать» without a reason is a re-roll: the graph re-ran with no new information
  // and returned the same answer (live 2026-11-23). The note is the human's channel into
  // ``revision_feedback``; it stays optional so a plain re-roll is still possible.
  // Kimi: no second composer under the answer — reveal the note only on rework intent.
  const [reviewNote, setReviewNote] = useState('');
  const [reviewNoteOpen, setReviewNoteOpen] = useState(false);
  const [multiSelected, setMultiSelected] = useState<string[]>([]);
  const reviewNoteRef = useRef<HTMLTextAreaElement>(null);

  const pending = local.status === 'pending';
  const isChoice = local.purpose === 'user_choice';
  const isTool = local.purpose === 'mcp_tool_approval';
  const isReview = local.purpose === 'quality_review';
  const isMultiChoice =
    isChoice && local.options.some(option => option.selection_mode === 'multiple');
  // Official Kimi filled glyphs (widget icon system) — not Lucide stroke chrome.
  const Mark = isChoice ? GlyphTodo : isTool ? GlyphSafe : GlyphExclamation;
  const mayNeedStepUp = isTool;

  function optionLeading(option: HITLCardView['options'][number]): ReactNode {
    const explicit = option.icon ?? iconForActionKind(option.kind);
    if (explicit) {
      return <TokenIcon token={explicit} size={16} />;
    }
    // Strip GFM emphasis so ``**file.docx**`` still gets a file glyph (055).
    const plainLabel = option.label.replace(/\*+/g, '').trim();
    if (isChoice && /\.\w{2,5}$/i.test(plainLabel)) {
      return <AttachmentFileIcon kind={attachmentFileKind(plainLabel)} size={20} />;
    }
    return null;
  }

  // Stable identity: the step-up listener lists it as a real dependency. An inline function
  // would re-subscribe the listener on every render, and a disable comment would hide it (084).
  const completeRespond = useCallback(
    async (
      actionId: string,
      actionToken: string,
      assertion: string | null,
      feedback: string | null,
      actionIds?: string[] | null
    ) => {
      const idempotencyKey = `ui-${local.card_id}-${actionId}`;
      const result = await respondHitlCard(
        local.card_id,
        actionId,
        actionToken,
        idempotencyKey,
        userId,
        orgId,
        assertion,
        feedback,
        actionIds
      );
      setLocal(result.resolve.card);
      setStepUpPending(null);
      setStepUpAssertion('');
      onResolved({
        card: result.resolve.card,
        resumed: result.resumed,
        revision: result.revision,
        responseShape: result.response_shape ?? null,
        answerSource: result.answer_source ?? null,
        clarifyAnswerSource: result.clarify_answer_source === true,
        attachmentScope: result.attachment_scope ?? null,
      });
    },
    [local.card_id, userId, orgId, onResolved]
  );

  useEffect(() => {
    if (!stepUpPending?.challenge.authorize_url) return;
    const expectedOrigin = authorizeOrigin(stepUpPending.challenge.authorize_url);
    if (!expectedOrigin) return;
    const pending = stepUpPending;

    function onMessage(event: MessageEvent) {
      if (event.origin !== expectedOrigin) return;
      const data = event.data;
      if (!data || typeof data !== 'object') return;
      const payload = data as { type?: unknown; assertion?: unknown };
      if (payload.type !== STEP_UP_MESSAGE_TYPE) return;
      if (typeof payload.assertion !== 'string' || !payload.assertion.trim()) return;
      const assertion = payload.assertion.trim();
      setStepUpAssertion(assertion);
      // Big Tech: IdP return completes the card — no paste/JWT chrome for the user.
      setBusyAction(pending.actionId);
      setError(null);
      void completeRespond(pending.actionId, pending.actionToken, assertion, null)
        .catch(err => setError(formatHitlError(err)))
        .finally(() => setBusyAction(null));
    }

    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [stepUpPending, completeRespond]);

  /** A reject on a review card may carry the human's reason; every other action may not. */
  function reviewFeedbackFor(actionId: string): string | null {
    if (!isReview || actionId !== 'reject') return null;
    const note = reviewNote.trim();
    return note ? note : null;
  }

  async function choose(actionId: string, actionToken: string) {
    if (!pending || busyAction || stepUpPending) return;
    const option = local.options.find(item => item.action_id === actionId);
    // Multi-select toggles stay local until confirm; single-click options (e.g. «Все файлы») submit now.
    if (isMultiChoice && option?.selection_mode === 'multiple') {
      setMultiSelected(prev =>
        prev.includes(actionId) ? prev.filter(id => id !== actionId) : [...prev, actionId]
      );
      setError(null);
      return;
    }
    // First «Переработать»: open the note (Kimi — no orphan input). Second click submits.
    if (isReview && actionId === 'reject' && !reviewNoteOpen) {
      setReviewNoteOpen(true);
      setError(null);
      queueMicrotask(() => reviewNoteRef.current?.focus());
      return;
    }
    setBusyAction(actionId);
    setError(null);
    try {
      let assertion: string | null = null;
      if (mayNeedStepUp) {
        const challenge = await fetchHitlStepUpChallenge(local.card_id, userId, orgId);
        if (challenge.required) {
          if (challenge.assertion) {
            assertion = challenge.assertion;
          } else if (challenge.method === 'idp_acr' || challenge.method === 'webauthn') {
            setStepUpPending({ actionId, actionToken, challenge });
            if (challenge.authorize_url) {
              openAuthorizeUrl(challenge.authorize_url);
            }
            return;
          } else {
            throw new Error(t('hitl.error.stepUpUnavailable'));
          }
        }
      }
      await completeRespond(actionId, actionToken, assertion, reviewFeedbackFor(actionId));
    } catch (err) {
      setError(formatHitlError(err));
    } finally {
      setBusyAction(null);
    }
  }

  async function confirmMultiSelection() {
    if (!pending || busyAction || stepUpPending) return;
    // Zero toggles → explicit «Без файлов» (filesel_none) when the card minted it.
    if (multiSelected.length === 0) {
      const noneOpt = local.options.find(option => option.action_id === 'filesel_none');
      if (!noneOpt) return;
      setBusyAction(noneOpt.action_id);
      setError(null);
      try {
        await completeRespond(noneOpt.action_id, noneOpt.action_token, null, null);
      } catch (err) {
        setError(formatHitlError(err));
      } finally {
        setBusyAction(null);
      }
      return;
    }
    const primaryId = multiSelected[0];
    const primary = local.options.find(option => option.action_id === primaryId);
    if (!primary) return;
    setBusyAction(primaryId);
    setError(null);
    try {
      await completeRespond(primaryId, primary.action_token, null, null, multiSelected);
    } catch (err) {
      setError(formatHitlError(err));
    } finally {
      setBusyAction(null);
    }
  }

  async function submitIdpAssertion() {
    if (!stepUpPending || busyAction) return;
    const token = stepUpAssertion.trim();
    if (!token) {
      setError(t('hitl.error.stepUpRequired'));
      return;
    }
    setBusyAction(stepUpPending.actionId);
    setError(null);
    try {
      await completeRespond(stepUpPending.actionId, stepUpPending.actionToken, token, null);
    } catch (err) {
      setError(formatHitlError(err));
    } finally {
      setBusyAction(null);
    }
  }

  const purposeClass = isChoice
    ? 'hitl-choice'
    : isTool
      ? 'hitl-tool'
      : isReview
        ? 'hitl-review'
        : '';
  // Big Tech / Cloudscape: show consequence, not ops floats. Numeric risk stays
  // server-side for TTL/escalation; UI only surfaces a qualitative chip when high.
  const showElevatedRisk = (isTool || isReview) && local.risk_score >= 0.7;
  // Review cards stay a slim action strip under the answer — no duplicate kicker,
  // no TTL line unless risk is elevated (TTL still enforced server-side).
  const showMeta = isReview ? showElevatedRisk : !isChoice && (showElevatedRisk || pending);
  const showKicker = !isReview;
  const bodyText = local.body?.trim() ?? '';
  const bodyParagraphs = bodyText ? bodyParagraphsOf(bodyText) : [];
  // Short action labels → segmented chips; file names / long prose → list rows.
  const choiceLayout =
    isChoice &&
    local.options.length > 0 &&
    local.options.length <= 4 &&
    local.options.every(option => {
      const plain = option.label.replace(/\*+/g, '').trim();
      return plain.length <= 42 && !/\.\w{2,5}$/i.test(plain);
    })
      ? 'chips'
      : 'list';
  const choiceHintId = isChoice ? `hitl-choice-hint-${local.card_id}` : undefined;

  return (
    <section
      className={`hitl-card status-${local.status}${purposeClass ? ` ${purposeClass}` : ''}${
        isChoice ? ` hitl-choice-${choiceLayout}` : ''
      }`}
      data-choice-count={isChoice ? local.options.length : undefined}
      aria-live="polite"
    >
      <header className="hitl-header">
        <Mark size={isReview || isChoice ? 16 : 18} className="hitl-mark" />
        <div>
          {showKicker ? (
            <p className="hitl-kicker">
              {isChoice
                ? t(isMultiChoice ? 'hitl.kicker.choiceMulti' : 'hitl.kicker.choice')
                : isTool
                  ? t('hitl.kicker.tool')
                  : t('hitl.kicker.review')}
            </p>
          ) : null}
          <h3>
            <InlineMarkdown text={local.title} />
          </h3>
          {bodyParagraphs.map(paragraph => (
            <p key={paragraph.key} className={paragraph.quoted ? 'hitl-quote' : undefined}>
              <InlineMarkdown text={paragraph.text} />
            </p>
          ))}
          {isChoice && pending ? (
            <p id={choiceHintId} className="sr-only">
              {t(isMultiChoice ? 'hitl.choiceHintMulti' : 'hitl.choiceHint')}
            </p>
          ) : null}
        </div>
      </header>

      {showMeta ? (
        <div className="hitl-meta">
          {showElevatedRisk ? (
            <span className="hitl-risk-chip">{t('hitl.riskElevated')}</span>
          ) : null}
          {pending && !isReview ? (
            <span>{t('hitl.expires', { time: formatDateTime(local.expires_at) })}</span>
          ) : null}
          {!pending ? <span className="hitl-status">{hitlStatusLabel(local.status)}</span> : null}
        </div>
      ) : null}

      {stepUpPending ? (
        <div className="hitl-step-up-form" role="group" aria-label={t('hitl.stepUpGroup')}>
          <p className="hitl-step-up-hint">
            {stepUpPending.challenge.authorize_url
              ? t('hitl.stepUpIdpOpened')
              : t('hitl.stepUpPaste')}
          </p>
          {!stepUpPending.challenge.authorize_url ? (
            <textarea
              className="hitl-step-up-input"
              rows={3}
              value={stepUpAssertion}
              onChange={event => setStepUpAssertion(event.target.value)}
              placeholder={t('hitl.stepUpPlaceholder')}
              disabled={busyAction !== null}
            />
          ) : null}
          <div className="hitl-options">
            {stepUpPending.challenge.authorize_url ? (
              <button
                type="button"
                className="action-card action-secondary"
                disabled={busyAction !== null}
                onClick={() => {
                  const url = stepUpPending.challenge.authorize_url;
                  if (url) openAuthorizeUrl(url);
                }}
              >
                <span>{t('hitl.stepUpOpenIdp')}</span>
              </button>
            ) : (
              <button
                type="button"
                className="action-card action-primary"
                disabled={busyAction !== null}
                onClick={() => void submitIdpAssertion()}
              >
                <span>{busyAction ? t('hitl.stepUpConfirming') : t('hitl.stepUpSubmit')}</span>
              </button>
            )}
            <button
              type="button"
              className="action-card action-secondary"
              disabled={busyAction !== null}
              onClick={() => {
                setStepUpPending(null);
                setStepUpAssertion('');
              }}
            >
              <span>{t('hitl.cancel')}</span>
            </button>
          </div>
        </div>
      ) : pending ? (
        <>
          {isReview && reviewNoteOpen ? (
            <label className="hitl-review-note">
              <span className="hitl-review-note__label">{t('hitl.reviewNoteLabel')}</span>
              <textarea
                ref={reviewNoteRef}
                className="hitl-review-note__input"
                rows={2}
                value={reviewNote}
                onChange={event => setReviewNote(event.target.value)}
                placeholder={t('hitl.reviewNotePlaceholder')}
                disabled={busyAction !== null}
              />
            </label>
          ) : null}
          <div
            className={`hitl-options${isChoice ? ' hitl-options-choice' : ''}`}
            role={isChoice ? (isMultiChoice ? 'group' : 'radiogroup') : 'group'}
            aria-label={isChoice ? t('hitl.choicesLabel') : t('hitl.actionsLabel')}
            aria-describedby={choiceHintId}
          >
            {local.options.map(option => {
              const toggled = multiSelected.includes(option.action_id);
              return (
                <button
                  key={option.action_id}
                  type="button"
                  role={
                    isChoice
                      ? option.selection_mode === 'multiple'
                        ? 'checkbox'
                        : 'radio'
                      : undefined
                  }
                  aria-checked={
                    isChoice
                      ? option.selection_mode === 'multiple'
                        ? toggled
                        : busyAction === option.action_id
                      : undefined
                  }
                  className={`action-card action-${option.style}${isChoice ? ' action-choice' : ''}${
                    busyAction === option.action_id ? ' is-busy' : ''
                  }${toggled ? ' is-selected' : ''}`}
                  disabled={busyAction !== null}
                  onClick={() => void choose(option.action_id, option.action_token)}
                >
                  {optionLeading(option)}
                  <span className="action-choice-label">
                    {busyAction === option.action_id ? (
                      hitlBusyLabel(local.purpose, stepUpPending !== null)
                    ) : (
                      <InlineMarkdown text={option.label} />
                    )}
                  </span>
                </button>
              );
            })}
          </div>
          {isMultiChoice && pending ? (
            <div className="hitl-options hitl-options-confirm">
              <button
                type="button"
                className="action-card action-primary"
                disabled={busyAction !== null}
                onClick={() => void confirmMultiSelection()}
              >
                <span>
                  {busyAction
                    ? hitlBusyLabel(local.purpose, stepUpPending !== null)
                    : multiSelected.length === 0
                      ? t('hitl.confirmNone')
                      : t('hitl.confirmSelection', { count: multiSelected.length })}
                </span>
              </button>
            </div>
          ) : null}
        </>
      ) : (
        <p className="hitl-resolved">{resolvedLabel(local.resolved_action_id, local.status)}</p>
      )}
      {error && <p className="msg-error">{error}</p>}
    </section>
  );
}

function resolvedLabel(
  actionId: string | null | undefined,
  status: HITLCardView['status']
): string {
  if (actionId === 'approve') return t('hitl.resolved.approved');
  if (actionId === 'reject') return t('hitl.resolved.rejected');
  if (status === 'expired' || status === 'auto_rejected' || status === 'dead_letter') {
    return hitlStatusLabel(status);
  }
  if (status === 'escalated') return hitlStatusLabel(status);
  return t('hitl.resolved.done');
}
