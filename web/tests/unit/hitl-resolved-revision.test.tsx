/**
 * HITL-резолв (W7b): ответ на карточку приносит и документ, и diff.
 *
 * Что здесь зафиксировано, потому что ломается молча:
 *  - `revision` из ответа `/hitl/{id}/respond` доезжает до обработчика чата вместе с
 *    `resumed`, иначе после reject документ заменяется, а разметка появляется только
 *    после перезагрузки;
 *  - отсутствие `revision` (одобрение, off-graph мутация) — это `undefined`, а не
 *    «пустой diff»: красит клиент только то, что сервер назвал индексами.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { HitlCards, type HitlResolvedEvent } from '../../src/components/HitlCards';
import type {
  ContentDocument,
  DocumentRevision,
  HITLCardView,
  HitlRespondResponse,
} from '../../src/types/contentDocument';

const respondHitlCard = vi.fn<(args: unknown[]) => Promise<HitlRespondResponse>>();

vi.mock('../../src/api/client', () => ({
  respondHitlCard: (...args: unknown[]) => respondHitlCard(args),
  fetchHitlStepUpChallenge: async () => ({ required: false, method: 'none' }),
}));

function doc(...texts: string[]): ContentDocument {
  return {
    schema_version: 1,
    locale: 'ru-RU',
    title: null,
    blocks: texts.map(text => ({ type: 'paragraph', text })),
    actions: [],
    meta: { confidence: 0.9, requires_review: false, source_refs: [] },
  };
}

function revision(): DocumentRevision {
  return {
    revision_of: 'prev-hash',
    changed_blocks: ['b1'],
    changed_block_indices: [0],
    removed_blocks: ['gone'],
    unchanged_blocks: 1,
  };
}

function card(overrides: Partial<HITLCardView> = {}): HITLCardView {
  return {
    card_id: 'card-1',
    thread_id: 'thread-1',
    task_id: 'task-1',
    purpose: 'quality_review',
    title: 'Проверьте ответ',
    options: [
      {
        action_id: 'reject',
        label: 'Доработать',
        kind: 'custom',
        style: 'primary',
        action_token: 'token-token-token-token-1234',
      },
    ],
    risk_score: 0.4,
    status: 'pending',
    created_at: '2026-01-01T00:00:00+00:00',
    expires_at: '2099-01-01T00:00:00+00:00',
    ...overrides,
  };
}

function respondWith(resumed: HitlRespondResponse['resumed'], rev: DocumentRevision | null) {
  respondHitlCard.mockResolvedValue({
    resolve: { card: card({ status: 'resolved' }), replayed: false, message: 'ok' },
    resumed,
    revision: rev,
  });
}

describe('HitlCards resolved event', () => {
  beforeEach(() => {
    respondHitlCard.mockReset();
  });

  it('carries the revision next to the replacement document', async () => {
    const events: HitlResolvedEvent[] = [];
    respondWith(
      {
        task_id: 'task-1',
        agent_role: 'formatter',
        status: 'success',
        confidence: 0.9,
        requires_review: false,
        error: null,
        output: doc('Исправлено.'),
        hitl_cards: [],
      } as never,
      revision()
    );

    render(<HitlCards cards={[card()]} onResolved={event => events.push(event)} />);
    // First click opens the note (Kimi: no orphan composer); second submits.
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));
    expect(respondHitlCard).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));

    await waitFor(() => expect(events).toHaveLength(1));
    expect(events[0].resumed?.output?.blocks).toHaveLength(1);
    expect(events[0].revision?.changed_block_indices).toEqual([0]);
  });

  it('leaves the revision absent when the resume produced no diff', async () => {
    const events: HitlResolvedEvent[] = [];
    respondWith(
      {
        task_id: 'task-1',
        agent_role: 'formatter',
        status: 'success',
        confidence: 0.9,
        requires_review: false,
        error: null,
        output: doc('Новый ответ.'),
        hitl_cards: [],
      } as never,
      null
    );

    render(<HitlCards cards={[card()]} onResolved={event => events.push(event)} />);
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));

    await waitFor(() => expect(events).toHaveLength(1));
    expect(events[0].revision).toBeNull();
  });

  it('sends the human note with a review reject — «Переработать» is a choice', async () => {
    respondWith(null, null);

    render(<HitlCards cards={[card()]} onResolved={() => undefined} />);
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));
    fireEvent.change(screen.getByPlaceholderText(/Необязательно/), {
      target: { value: '  добавь срок оплаты  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));

    await waitFor(() => expect(respondHitlCard).toHaveBeenCalled());
    const args = respondHitlCard.mock.calls[0][0] as unknown[];
    // respondHitlCard(cardId, actionId, token, idempotencyKey, userId, orgId, assertion, feedback)
    expect(args[1]).toBe('reject');
    expect(args[7]).toBe('добавь срок оплаты');
  });

  it('never sends a note on approve', async () => {
    respondWith(
      {
        task_id: 'task-1',
        agent_role: 'formatter',
        status: 'success',
        confidence: 0.9,
        requires_review: false,
        error: null,
        output: doc('Принято.'),
        hitl_cards: [],
      } as never,
      null
    );

    render(
      <HitlCards
        cards={[
          card({
            options: [
              {
                action_id: 'approve',
                label: 'Подтвердить',
                kind: 'approve',
                style: 'primary',
                action_token: 'token-token-token-token-1234',
              },
              {
                action_id: 'reject',
                label: 'Доработать',
                kind: 'custom',
                style: 'secondary',
                action_token: 'token-token-token-token-5678',
              },
            ],
          }),
        ]}
        onResolved={() => undefined}
      />
    );
    // Open note via rework intent, type, then approve — feedback must stay on reject only.
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));
    fireEvent.change(screen.getByPlaceholderText(/Необязательно/), {
      target: { value: 'не должно уйти' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Подтвердить/ }));

    await waitFor(() => expect(respondHitlCard).toHaveBeenCalled());
    const args = respondHitlCard.mock.calls[0][0] as unknown[];
    expect(args[1]).toBe('approve');
    expect(args[7]).toBeNull();
  });

  it('keeps the review note closed until rework is clicked', () => {
    render(<HitlCards cards={[card()]} onResolved={() => undefined} />);
    expect(screen.queryByPlaceholderText(/Необязательно/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Доработать/ }));
    expect(screen.getByPlaceholderText(/Необязательно/)).toBeInTheDocument();
    expect(respondHitlCard).not.toHaveBeenCalled();
  });

  it('shows purpose-matched busy copy on file choice — never «Сохраняем…»', async () => {
    let finish!: (value: HitlRespondResponse) => void;
    respondHitlCard.mockImplementation(
      () =>
        new Promise<HitlRespondResponse>(resolve => {
          finish = resolve;
        })
    );

    render(
      <HitlCards
        cards={[
          card({
            purpose: 'user_choice',
            title: 'Выберите файл',
            options: [
              {
                action_id: 'file:a',
                label: 'Договор оказания услуг.docx',
                kind: 'custom',
                style: 'primary',
                action_token: 'token-token-token-token-aaaa',
              },
              {
                action_id: 'file:b',
                label: 'Договор_2.docx',
                kind: 'custom',
                style: 'secondary',
                action_token: 'token-token-token-token-bbbb',
              },
            ],
          }),
        ]}
        onResolved={() => undefined}
      />
    );

    fireEvent.click(screen.getByRole('radio', { name: /Договор_2\.docx/ }));
    expect(await screen.findByText('Выбираем…')).toBeTruthy();
    expect(screen.queryByText('Сохраняем…')).toBeNull();

    finish({
      resolve: {
        card: card({ purpose: 'user_choice', status: 'resolved' }),
        replayed: false,
        message: 'ok',
      },
      resumed: null,
      revision: null,
    });
    await waitFor(() => expect(screen.queryByText('Выбираем…')).toBeNull());
  });
});
