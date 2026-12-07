/**
 * Барьер доступа к треду: вместо пустого «нового чата» человек читает факт отказа.
 *
 * Проверяем ровно то, за что элемент отвечает: он объявлен assistive-технологиям как
 * alert, показывает обе строки (что случилось и что делать) и не предлагает ничего,
 * кроме единственного доступного действия.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ThreadAccessNotice } from '../../src/components/ThreadAccessNotice';
import { t } from '../../src/i18n';

describe('ThreadAccessNotice', () => {
  it('states the denial and the way out as an alert', () => {
    render(
      <ThreadAccessNotice
        title={t('error.sessionForbidden')}
        hint={t('thread.accessDeniedHint')}
        actionLabel={t('header.newChat')}
        onAction={() => undefined}
      />
    );

    const notice = screen.getByRole('alert');
    expect(notice).toHaveTextContent(t('error.sessionForbidden'));
    expect(notice).toHaveTextContent(t('thread.accessDeniedHint'));
    expect(screen.getByRole('button', { name: t('header.newChat') })).toBeTruthy();
  });

  it('runs the one available action', () => {
    const onAction = vi.fn();
    render(
      <ThreadAccessNotice
        title={t('error.sessionForbidden')}
        hint={t('thread.accessDeniedHint')}
        actionLabel={t('header.newChat')}
        onAction={onAction}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: t('header.newChat') }));
    expect(onAction).toHaveBeenCalledTimes(1);
  });
});
