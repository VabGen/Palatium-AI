import {
  isAnswerSourceStatusActive,
  type AnswerSourceChrome,
  type AnswerSourceStatusChipId,
} from '../lib/answerSourceChrome';
import { IconFileText, IconFolder, IconPages } from '../icons/kimiStroke';

export type AnswerSourceStatusProps = {
  chrome: AnswerSourceChrome | null;
  labels: {
    group: string;
    knowledge: string;
    edms: string;
    attachments: string;
    clarify: string;
  };
};

const CHIP_ICON: Record<AnswerSourceStatusChipId, typeof IconFolder> = {
  knowledge: IconPages,
  edms: IconFolder,
  attachments: IconFileText,
};

const CHIP_ORDER: AnswerSourceStatusChipId[] = ['knowledge', 'edms', 'attachments'];

/**
 * Read-only Continuity world status in the composer (ADR 0032, P7-A5).
 *
 * One indicator, not a row of pills: three side-by-side chips read as mode toggles the
 * user could press, while the product only ever *reports* the world it already chose.
 * The label («Источник ответа») plus the chosen world is the whole control surface — the
 * real choice stays the ask itself, and a true `source_policy` control is a separate
 * contract change (P7 owner decision 2026-12-06).
 */
export function AnswerSourceStatus({ chrome, labels }: AnswerSourceStatusProps) {
  if (!chrome) return null;
  if (chrome.kind === 'clarify_source') {
    return (
      <div className="answer-source-status is-clarify" role="status" aria-label={labels.clarify}>
        <span className="answer-source-status-label">{labels.clarify}</span>
      </div>
    );
  }
  const active = CHIP_ORDER.find(id => isAnswerSourceStatusActive(id, chrome));
  // ``memory`` / ``dialog`` / ``none`` have no chip copy yet; an empty pill is worse than
  // no status line, and inventing a name for a world would be a promise nobody reviewed.
  if (!active) return null;
  const labelFor = (id: AnswerSourceStatusChipId): string => {
    if (id === 'knowledge') return labels.knowledge;
    if (id === 'edms') return labels.edms;
    return labels.attachments;
  };
  const Icon = CHIP_ICON[active];

  return (
    <div className="answer-source-status" role="status" aria-label={labels.group}>
      <span className="answer-source-status-label">{labels.group}</span>
      <span className="answer-source-chip is-active" aria-current="true">
        <Icon size={14} />
        <span>{labelFor(active)}</span>
      </span>
    </div>
  );
}
