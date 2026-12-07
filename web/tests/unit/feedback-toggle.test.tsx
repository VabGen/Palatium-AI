import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { useState } from 'react';
import { beforeEach, describe, expect, it } from 'vitest';

import { sendFeedback } from '../../src/api/client';
import { MessageActions } from '../../src/components/MessageChrome';
import { t } from '../../src/i18n';
import {
  resolveMessageFeedbackAction,
  type MessageFeedbackRating,
} from '../../src/lib/messageFeedback';
import { setAuthToken, setRuntimeMode } from '../../src/runtime/auth';
import { server } from '../msw';

const FEEDBACK_URL = '*/api/feedback';

function FeedbackToggleHarness({ messageId }: { messageId: string }) {
  const [rating, setRating] = useState<MessageFeedbackRating | null>(null);
  const [sending, setSending] = useState(false);

  const onToggle = async (clicked: MessageFeedbackRating) => {
    if (sending) return;
    const action = resolveMessageFeedbackAction(rating, clicked);
    setSending(true);
    setRating(action === 'clear' ? null : action);
    try {
      await sendFeedback(messageId, action, 'user-1', 'org-1', 'thread-1');
    } finally {
      setSending(false);
    }
  };

  return (
    <MessageActions
      onCopy={() => undefined}
      onLike={() => void onToggle('like')}
      onDislike={() => void onToggle('dislike')}
      liked={rating === 'like'}
      disliked={rating === 'dislike'}
      disabled={sending}
    />
  );
}

beforeEach(() => {
  setRuntimeMode('standalone');
  setAuthToken('tok-1');
});

describe('resolveMessageFeedbackAction', () => {
  it('clears when the active rating is clicked again', () => {
    expect(resolveMessageFeedbackAction(null, 'like')).toBe('like');
    expect(resolveMessageFeedbackAction('like', 'like')).toBe('clear');
    expect(resolveMessageFeedbackAction('like', 'dislike')).toBe('dislike');
  });
});

describe('feedback thumbs wire', () => {
  it('posts like then clear on a second like click', async () => {
    const bodies: Array<Record<string, unknown>> = [];
    server.use(
      http.post(FEEDBACK_URL, async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        const feedback = bodies.at(-1)?.feedback;
        return HttpResponse.json({
          status: feedback === 'clear' ? 'cleared' : 'stored',
          rating: feedback === 'clear' ? null : feedback,
        });
      })
    );

    render(<FeedbackToggleHarness messageId="msg-1" />);
    const like = screen.getByRole('button', { name: t('action.like') });

    fireEvent.click(like);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      message_id: 'msg-1',
      feedback: 'like',
      thread_id: 'thread-1',
      org_id: 'org-1',
    });

    fireEvent.click(like);
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toEqual({
      message_id: 'msg-1',
      feedback: 'clear',
      thread_id: 'thread-1',
      org_id: 'org-1',
    });
  });
});
