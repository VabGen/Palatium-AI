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
 */
export function isThreadAccessDenied(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}
