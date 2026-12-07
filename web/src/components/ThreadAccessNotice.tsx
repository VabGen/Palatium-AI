import { IconShieldAlert } from '../icons/kimiStroke';

export type ThreadAccessNoticeProps = {
  title: string;
  hint: string;
  actionLabel: string;
  onAction: () => void;
};

/**
 * [ZONE_BODY] — the ownership gate refused this chat (403).
 *
 * Without it the failed reads degrade to «files: none» + «messages: none», i.e. a
 * brand-new empty chat where the person's turn and attachments used to be. The
 * barrier states the fact the server gave us (access denied), keeps the reason out
 * of the console only, and offers the single action that is still available.
 */
export function ThreadAccessNotice({
  title,
  hint,
  actionLabel,
  onAction,
}: ThreadAccessNoticeProps) {
  return (
    <div className="thread-access" role="alert" data-testid="thread-access-notice">
      <span className="thread-access__icon" aria-hidden>
        <IconShieldAlert size={20} />
      </span>
      <div className="thread-access__text">
        <p className="thread-access__title">{title}</p>
        <p className="thread-access__hint">{hint}</p>
      </div>
      <button type="button" className="thread-access__action" onClick={onAction}>
        {actionLabel}
      </button>
    </div>
  );
}
