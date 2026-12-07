// web/tests/unit/composer-text-carrier.test.ts

/**
 * A document-sized ask travels as a file — on submit, not only on paste.
 *
 * The server refuses prose above `AUTO_ATTACH_CHARS` with `422 long_ask_needs_attachment`
 * (`domain/policies/turn_input.py` → `route_text_from_chat`). Paste already converted at
 * that boundary; typed text did not, so the person met an error they could not act on.
 * The pins here: one threshold shared by both entry points, the boundary itself (equal
 * lengths still travel as prose), and that only a *ready* attachment lifts the rule.
 */
import { describe, expect, it } from 'vitest';

import {
  AUTO_ATTACH_CHARS,
  shouldAttachOnSubmit,
  shouldAutoAttachText,
} from '../../src/lib/attachments';

function textOfLength(length: number): string {
  return 'а'.repeat(length);
}

describe('composer submit carrier', () => {
  it('converts exactly where paste converts — one threshold, two entry points', () => {
    for (const length of [0, 1, AUTO_ATTACH_CHARS - 1, AUTO_ATTACH_CHARS, AUTO_ATTACH_CHARS + 1]) {
      const text = textOfLength(length);
      expect(shouldAttachOnSubmit(text, 0)).toBe(shouldAutoAttachText(text));
    }
  });

  it('keeps the boundary closed at the limit and open one character later', () => {
    expect(shouldAttachOnSubmit(textOfLength(AUTO_ATTACH_CHARS), 0)).toBe(false);
    expect(shouldAttachOnSubmit(textOfLength(AUTO_ATTACH_CHARS + 1), 0)).toBe(true);
  });

  it('never converts when a ready attachment already carries the turn', () => {
    expect(shouldAttachOnSubmit(textOfLength(AUTO_ATTACH_CHARS + 1), 1)).toBe(false);
    expect(shouldAttachOnSubmit(textOfLength(AUTO_ATTACH_CHARS * 3), 2)).toBe(false);
  });
});
