import { useCallback, useEffect, useId, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import toast from 'react-hot-toast';
import { createSkillDraft, saveUserSkill, type SkillDraftPayload } from '../api/client';
import { t } from '../i18n';
import { saveTextFile } from '../lib/download';
import { formatFileSize } from '../lib/formatFileSize';
import { userFacingErrorText } from '../lib/userFacingError';
import {
  IconCopy,
  IconDownload,
  IconFileText,
  IconPaperclip,
  IconShieldAlert,
  IconSpark,
  IconX,
} from '../icons/kimiStroke';
import { KimiDialog } from './KimiDialog';

export type SkillDraftDialogProps = {
  open: boolean;
  onClose: () => void;
  /** Server-advertised intake: 0 means this deployment cannot draft at all. */
  maxFiles: number;
  maxFileBytes: number;
  /** Lowercase extensions the wired parser supports, e.g. `['docx', 'pdf']`. */
  extensions: readonly string[];
  /** Called after the draft is stored: the page reloads so the new card appears. */
  onSaved?: (name: string) => void;
};

type DraftTab = 'skill' | 'reference';

function extensionOf(filename: string): string {
  const dot = filename.lastIndexOf('.');
  return dot >= 0 ? filename.slice(dot + 1).toLowerCase() : '';
}

/**
 * «Документ в навык»: upload → draft → review, matching kimi.ai's dialog.
 *
 * The draft is composed on the server from the user's own bytes (``POST /api/skills/draft``)
 * and nothing is written: the catalog's write path is HITL-gated (ADR-0035), so this dialog
 * hands over a ready skill folder instead of pretending the save already happened.
 */
export function SkillDraftDialog({
  open,
  onClose,
  maxFiles,
  maxFileBytes,
  extensions,
  onSaved,
}: SkillDraftDialogProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const [files, setFiles] = useState<readonly File[]>([]);
  const [description, setDescription] = useState('');
  const [name, setName] = useState('');
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<SkillDraftPayload | null>(null);
  const [tab, setTab] = useState<DraftTab>('skill');
  const [saving, setSaving] = useState(false);
  /* The name the server stored, or null: the save button is one-shot per draft. */
  const [savedName, setSavedName] = useState<string | null>(null);

  /* Reopening resets the form by remounting: the parent mounts this dialog only while
     it is open, so no effect has to clear seven pieces of state on every open. */
  useEffect(
    () => () => {
      abortRef.current?.abort();
      abortRef.current = null;
    },
    []
  );

  const accept = extensions.map(extension => `.${extension}`).join(',');
  const canBuild = !busy && files.length > 0 && description.trim().length > 0 && maxFiles > 0;

  const addFiles = useCallback(
    (incoming: readonly File[]) => {
      setError('');
      const next = [...files];
      for (const file of incoming) {
        if (next.length >= maxFiles) {
          setError(t('skills.draft.tooMany', { max: String(maxFiles) }));
          break;
        }
        const extension = extensionOf(file.name);
        if (!extensions.includes(extension)) {
          setError(t('skills.draft.badType', { name: file.name }));
          continue;
        }
        if (file.size > maxFileBytes) {
          setError(
            t('skills.draft.tooBig', { name: file.name, size: formatFileSize(maxFileBytes) })
          );
          continue;
        }
        /* Same document dropped twice is one source, not two quotes in reference.md. */
        if (next.some(item => item.name === file.name && item.size === file.size)) continue;
        next.push(file);
      }
      setFiles(next);
    },
    [extensions, files, maxFileBytes, maxFiles]
  );

  const removeFile = (index: number) => {
    setFiles(previous => previous.filter((_, current) => current !== index));
  };

  const build = async () => {
    if (!canBuild) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true);
    setError('');
    try {
      const payload = await createSkillDraft(
        [...files],
        description,
        name,
        undefined,
        undefined,
        controller.signal
      );
      if (controller.signal.aborted) return;
      setDraft(payload);
      setTab('skill');
      if (payload.warnings.length > 0) {
        toast(t('skills.draft.warningsToast'));
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(userFacingErrorText(err, t('skills.draft.failed')));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  const content = draft ? (tab === 'skill' ? draft.skill_md : draft.reference_md) : '';
  const filename = tab === 'skill' ? 'SKILL.md' : 'reference.md';

  const copyDraft = () => {
    if (!draft) return;
    void navigator.clipboard
      ?.writeText(content)
      .then(() => toast.success(t('skills.copied')))
      .catch(() => toast.error(t('skills.copyFailed')));
  };

  const downloadDraft = () => {
    if (!draft) return;
    saveTextFile(content, filename);
  };

  const saveDraft = async () => {
    if (!draft || saving || savedName || !draft.lint_ok) return;
    setSaving(true);
    setError('');
    try {
      const card = await saveUserSkill({
        name: draft.name,
        description: draft.description,
        category: draft.category,
        skill_md: draft.skill_md,
        reference_md: draft.reference_md,
      });
      setSavedName(card.name);
      toast.success(t('skills.draft.saved', { name: card.name }));
      onSaved?.(card.name);
    } catch (err) {
      setError(userFacingErrorText(err, t('skills.draft.saveFailed')));
    } finally {
      setSaving(false);
    }
  };

  const close = useCallback(() => {
    abortRef.current?.abort();
    onClose();
  }, [onClose]);

  const footer = draft ? (
    <>
      <button
        type="button"
        className="kimi-btn kimi-btn--ghost"
        onClick={() => {
          setDraft(null);
          setSavedName(null);
          setError('');
        }}
      >
        {t('skills.draft.back')}
      </button>
      {savedName ? (
        <button type="button" className="kimi-btn kimi-btn--primary" onClick={close}>
          {t('skills.draft.done')}
        </button>
      ) : (
        <button
          type="button"
          className="kimi-btn kimi-btn--primary"
          disabled={saving || !draft.lint_ok}
          onClick={() => void saveDraft()}
        >
          {saving ? t('skills.draft.saving') : t('skills.draft.save')}
        </button>
      )}
    </>
  ) : (
    <>
      <button type="button" className="kimi-btn kimi-btn--ghost" onClick={close}>
        {t('skills.draft.cancel')}
      </button>
      <button
        type="button"
        className="kimi-btn kimi-btn--primary"
        disabled={!canBuild}
        onClick={() => void build()}
      >
        {busy ? t('skills.draft.building') : t('skills.draft.build')}
      </button>
    </>
  );

  return (
    <KimiDialog
      open={open}
      title={draft ? draft.name : t('skills.draft.title')}
      description={
        draft
          ? draft.description
          : t('skills.draft.desc', {
              max: String(maxFiles),
              formats: extensions.map(extension => extension.toUpperCase()).join(', '),
            })
      }
      closeLabel={t('skills.close')}
      onClose={close}
      size="lg"
      footer={footer}
    >
      {draft ? (
        <div className="skill-draft">
          <div className="skill-draft__sources" role="list">
            {draft.sources.map(source => (
              <span
                key={source.filename}
                role="listitem"
                className={`skill-draft__source${source.error ? ' is-error' : ''}`}
                title={source.error ?? undefined}
              >
                <IconFileText size={14} />
                <span className="skill-draft__source-name">{source.filename}</span>
                <span className="skill-draft__source-meta">
                  {source.error
                    ? t('skills.draft.sourceFailed')
                    : t('skills.draft.sourceMeta', {
                        chars: String(source.chars),
                        pages: String(source.pages),
                      })}
                </span>
              </span>
            ))}
          </div>

          {draft.warnings.length > 0 || !draft.lint_ok ? (
            <div className="skill-draft__warnings" role="status">
              <IconShieldAlert size={15} />
              <div>
                {!draft.lint_ok ? (
                  <p className="skill-draft__warning">
                    {t('skills.draft.lintFailed')}: {draft.lint_errors.join('; ')}
                  </p>
                ) : null}
                {draft.warnings.map(warning => (
                  <p key={warning} className="skill-draft__warning">
                    {warning}
                  </p>
                ))}
              </div>
            </div>
          ) : null}

          <div className="skill-draft__pane">
            <header className="skill-draft__toolbar">
              <div className="skill-draft__tabs" role="tablist" aria-label={t('skills.files')}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === 'skill'}
                  className={`skill-draft__tab${tab === 'skill' ? ' is-active' : ''}`}
                  onClick={() => setTab('skill')}
                >
                  SKILL.md
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === 'reference'}
                  className={`skill-draft__tab${tab === 'reference' ? ' is-active' : ''}`}
                  onClick={() => setTab('reference')}
                >
                  reference.md
                </button>
              </div>
              <div className="skill-detail__tools">
                <button
                  type="button"
                  className="skill-detail__tool icon-hover"
                  aria-label={t('skills.copy')}
                  title={t('skills.copy')}
                  onClick={copyDraft}
                >
                  <IconCopy size={16} />
                </button>
                <button
                  type="button"
                  className="skill-detail__tool icon-hover"
                  aria-label={t('skills.download')}
                  title={t('skills.download')}
                  onClick={downloadDraft}
                >
                  <IconDownload size={16} />
                </button>
              </div>
            </header>
            <div className="skill-draft__scroll">
              <div className="skill-detail__body">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
              </div>
            </div>
          </div>
          <p className="skill-draft__note">{t('skills.draft.note')}</p>
          {savedName ? (
            <p className="skill-draft__saved" role="status">
              {t('skills.draft.savedHint')}
            </p>
          ) : null}
          {error ? (
            <p className="skill-draft__error" role="alert">
              <IconSpark size={14} />
              {error}
            </p>
          ) : null}
        </div>
      ) : (
        <div className="skill-draft">
          <label
            className={`skill-draft__drop${dragging ? ' is-dragging' : ''}${maxFiles === 0 ? ' is-disabled' : ''}`}
            htmlFor={inputId}
            onDragOver={event => {
              event.preventDefault();
              if (maxFiles > 0) setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={event => {
              event.preventDefault();
              setDragging(false);
              if (maxFiles > 0) addFiles(Array.from(event.dataTransfer.files));
            }}
          >
            <input
              id={inputId}
              ref={inputRef}
              className="skill-draft__input"
              type="file"
              multiple
              accept={accept}
              aria-label={t('skills.draft.dropTitle')}
              disabled={maxFiles === 0}
              onChange={event => {
                addFiles(Array.from(event.target.files ?? []));
                /* Reset so re-picking the same file still fires onChange. */
                if (inputRef.current) inputRef.current.value = '';
              }}
            />
            <span className="skill-draft__drop-icon" aria-hidden>
              <IconPaperclip size={18} />
            </span>
            <span className="skill-draft__drop-title">{t('skills.draft.dropTitle')}</span>
            <span className="skill-draft__drop-hint">
              {t('skills.draft.dropHint', {
                formats: extensions.map(extension => extension.toUpperCase()).join(', '),
                size: formatFileSize(maxFileBytes),
              })}
            </span>
          </label>

          {files.length > 0 ? (
            <ul className="skill-draft__files">
              {files.map((file, index) => (
                <li key={`${file.name}-${file.size}`} className="skill-draft__file">
                  <IconFileText size={15} />
                  <span className="skill-draft__file-name">{file.name}</span>
                  <span className="skill-draft__file-size">{formatFileSize(file.size)}</span>
                  <button
                    type="button"
                    className="skill-draft__file-remove icon-hover"
                    aria-label={t('skills.draft.removeFile', { name: file.name })}
                    onClick={() => removeFile(index)}
                  >
                    <IconX size={14} />
                  </button>
                </li>
              ))}
            </ul>
          ) : null}

          <label className="skill-draft__field">
            <span className="skill-draft__label">{t('skills.draft.descriptionLabel')}</span>
            <textarea
              className="skill-draft__textarea"
              data-autofocus
              rows={3}
              maxLength={500}
              value={description}
              placeholder={t('skills.draft.descriptionPlaceholder')}
              onChange={event => setDescription(event.target.value)}
            />
          </label>

          <label className="skill-draft__field">
            <span className="skill-draft__label">{t('skills.draft.nameLabel')}</span>
            <input
              className="skill-draft__text"
              value={name}
              maxLength={64}
              placeholder={t('skills.draft.namePlaceholder')}
              onChange={event => setName(event.target.value)}
            />
            <span className="skill-draft__hint">{t('skills.draft.nameHint')}</span>
          </label>

          {error ? (
            <p className="skill-draft__error" role="alert">
              <IconSpark size={14} />
              {error}
            </p>
          ) : null}
        </div>
      )}
    </KimiDialog>
  );
}
