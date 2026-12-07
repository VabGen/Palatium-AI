/**
 * Toggle rule for assistant thumbs: second click on the active rating clears the row.
 * Kept out of ChatShell so the wire test can exercise the same decision the UI uses.
 */
export type MessageFeedbackRating = 'like' | 'dislike';

export function resolveMessageFeedbackAction(
  current: MessageFeedbackRating | null,
  clicked: MessageFeedbackRating
): MessageFeedbackRating | 'clear' {
  return current === clicked ? 'clear' : clicked;
}
