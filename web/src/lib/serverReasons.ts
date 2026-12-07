// web/src/lib/serverReasons.ts

/**
 * Closed set: API `detail` values that are *machine reasons*, not sentences (F25, F27–F29).
 *
 * The server answers a refusal with a stable token (`empty_turn_text`, `memory_scope_denied`)
 * because a user-facing string must have one owner, and that owner is this catalog — the same
 * rule that closed the formatter `error` field (`lib/hitl.ts::MACHINE_CODE_COPY`). Anything
 * outside this map is not ours to translate: callers keep their own fallback instead of
 * printing a token at a person.
 */
import { t } from '../i18n';
import type { MessageKey } from '../i18n/messages';

const SERVER_REASON_COPY: Record<string, MessageKey> = {
  /** The user message had no words after the input boundary sanitised it (F27). */
  empty_turn_text: 'error.emptyMessage',
  /** Document-sized ask arrived without a file; the long text must be an attachment. */
  long_ask_needs_attachment: 'error.longAskNeedsFile',
  /** Memory stage missing/unwired — was `Memory clear unavailable` and friends (F28). */
  memory_unavailable: 'memory.error.unavailable',
  /** W11 isolation: the thread's last turn set `use_memory=false` (F28). */
  memory_disabled_for_session: 'memory.error.disabledForSession',
  /** A stage rejected the payload (kind/type/entry_key) — its prose was developer text (F28). */
  memory_request_invalid: 'memory.error.requestFailed',
  /** `SecretScanError`: the scanner's field name was reaching the toast (F28). */
  memory_text_secret_detected: 'memory.error.secretDetected',
  /** The client named another user/thread/tenant scope — a typed denial, not a sentence (F28). */
  memory_scope_denied: 'memory.error.scopeDenied',
  /** Kill switch stopped the turn — its English sentence used to be the answer (F29). */
  turn_blocked_by_kill_switch: 'error.killSwitch',
  /** A cost budget refused the turn; the figures (and tenant key) stay in the log (F29). */
  turn_cost_budget_exceeded: 'error.budgetExceeded',
  /** The caller does not own the thread — `Not allowed to access this session` (F29). */
  session_access_denied: 'error.sessionForbidden',
  /** `attachment not found: <uuid>` used to print the UUID in the bubble (F29). */
  attachment_not_found: 'error.attachmentNotFound',
  /** `attachment <uuid> is not usable (state=…)` leaked the id and the row state (F29). */
  attachment_not_usable: 'error.attachmentNotReady',
  /** `thread_id is required for attach mode` — our wording for an unusable upload (F29). */
  attachment_thread_required: 'error.attachmentThreadRequired',
  /** `attachment intake refused (<reason>)` — the internal reason code stayed internal (F29). */
  attachment_refused: 'error.attachmentRefused',
  /** ADR 0029: CODE_EXECUTE_ENABLED=false (403). */
  code_execute_disabled: 'code.error.disabled',
  /** ADR 0029: service not wired (503). */
  code_execute_unavailable: 'code.error.unavailable',
  /** ADR 0029: invalid Run payload (400). */
  code_execute_request_invalid: 'code.error.requestInvalid',
  /** ADR 0044: deployment needs MFA step-up, so the click falls back to the card (409). */
  code_execute_step_up_required: 'code.error.stepUp',
};

/** Localized copy for a known server reason code, or `null` when the code is not ours. */
export function serverReasonCopy(code: string): string | null {
  const key = SERVER_REASON_COPY[code];
  return key ? t(key) : null;
}
