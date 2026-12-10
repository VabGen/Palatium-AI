import { ApiError } from '../api/client';

/**
 * `GET /api/sessions/{id}/turns` and `GET /api/attachments?thread_id=` answer 403 for
 * exactly one reason: the ownership gate refused the caller
 * (`presentation/security/ownership.py`). A 404 means «no such thread» and stays a
 * normal empty read, so it is deliberately not a denial.
 *
 * The distinction matters because both reads degrade silently on purpose (the rail
 * falls back to message rows, the lenta stays empty). A 403 is the one case where
 * silence is a lie: the thread exists, its turn and files exist, and none of them
 * belong to the current actor.
 *
 * The barrier is keyed on the **token**, not on the status: behind a reverse proxy a
 * 403 also arrives from a WAF or a CSRF guard, where «the server closed access to this
 * dialog» would be a false statement about a system that never saw the thread (F29).
 * The token is the server's own refusal (`presentation/api/refusal_reasons.py` →
 * `SESSION_ACCESS_DENIED`); its catalog copy lives in `lib/serverReasons.ts`, and
 * `tests/unit/thread-access.test.ts` pins the two spellings together.
 */
export const SESSION_ACCESS_DENIED = 'session_access_denied';

export function isThreadAccessDenied(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && error.code === SESSION_ACCESS_DENIED;
}
