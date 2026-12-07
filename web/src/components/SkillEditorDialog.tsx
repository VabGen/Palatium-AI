import { useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { fetchSkillFile, updateUserSkill, type SkillCardSummary } from '../api/client';
import { t } from '../i18n';
import { userFacingErrorText } from '../lib/userFacingError';
import { useAssistantRuntime } from '../runtime/useRuntime';
import { KimiDialog } from './KimiDialog';

export type SkillEditorDialogProps = {
  open: boolean;
  /** The caller's own skill: the only kind the server lets this dialog write. */
  name: string;
  hasReference: boolean;
  onClose: () => void;
  onSaved: (card: SkillCardSummary) => void;
};

type EditorTab = 'skill' | 'reference';

/**
 * Kimi's pencil: edit the body of a skill the caller authored.
 *
 * The two stored files are loaded from the same endpoints the detail pane reads, so the
 * editor cannot start from a stale copy. Saving is a plain ``PUT /api/skills/{name}``:
 * the server re-parses the frontmatter and re-runs the content lint, so a typo that
 * would break routing is rejected instead of stored. A shipped skill never reaches this
 * dialog — the page only renders the pencil when ``origin === 'user'``.
 */
export function SkillEditorDialog({
  open,
  name,
  hasReference,
  onClose,
  onSaved,
}: SkillEditorDialogProps) {
  const abortRef = useRef<AbortController | null>(null);
  const { userId, orgId } = useAssistantRuntime();
  const [tab, setTab] = useState<EditorTab>('skill');
  const [skillMd, setSkillMd] = useState('');
  const [referenceMd, setReferenceMd] = useState('');
  const [referenceLoaded, setReferenceLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    abortRef.current = controller;
    const load = async () => {
      const body = await fetchSkillFile(name, 'SKILL.md', userId, orgId, controller.signal);
      if (controller.signal.aborted) return;
      setSkillMd(body.content);
      if (hasReference) {
        /* A missing reference is not an error: the card may have been edited elsewhere,
           and the editor can still save the body it did load. */
        try {
          const reference = await fetchSkillFile(
            name,
            'reference.md',
            userId,
            orgId,
            controller.signal
          );
          if (!controller.signal.aborted) {
            setReferenceMd(reference.content);
            setReferenceLoaded(true);
          }
        } catch {
          if (!controller.signal.aborted) setReferenceMd('');
        }
      }
      if (!controller.signal.aborted) setLoading(false);
    };
    void load().catch((err: unknown) => {
      if (controller.signal.aborted) return;
      setLoadError(userFacingErrorText(err, t('skills.editFailed')));
      setLoading(false);
    });
    return () => controller.abort();
  }, [name, hasReference, userId, orgId]);

  const save = async () => {
    if (saving || loading || !skillMd.trim()) return;
    setSaving(true);
    try {
      const card = await updateUserSkill(
        name,
        skillMd,
        /* Only send the reference the editor actually loaded: an unreadable reference
           must not be erased by a save of the body. */
        referenceLoaded ? referenceMd : undefined,
        userId,
        orgId
      );
      toast.success(t('skills.editSaved', { name: card.name }));
      onSaved(card);
    } catch (err: unknown) {
      toast.error(userFacingErrorText(err, t('skills.editFailed')));
    } finally {
      setSaving(false);
    }
  };

  const close = () => {
    if (saving) return;
    onClose();
  };

  const footer = (
    <>
      <button type="button" className="kimi-btn kimi-btn--ghost" onClick={close}>
        {t('skills.draft.cancel')}
      </button>
      <button
        type="button"
        className="kimi-btn kimi-btn--primary"
        disabled={saving || loading || !skillMd.trim()}
        onClick={() => void save()}
      >
        {saving ? t('skills.editSaving') : t('skills.editSave')}
      </button>
    </>
  );

  return (
    <KimiDialog
      open={open}
      title={t('skills.editTitle')}
      description={t('skills.editDesc', { name })}
      closeLabel={t('skills.close')}
      onClose={close}
      size="lg"
      footer={footer}
    >
      <div className="skill-editor">
        {loadError ? (
          <div className="skill-detail__state" role="alert">
            <p>{loadError}</p>
          </div>
        ) : null}
        {loading ? <p className="skill-detail__state">{t('skills.editLoading')}</p> : null}
        {!loading && !loadError ? (
          <>
            {hasReference ? (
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
            ) : null}
            <textarea
              className="kimi-textarea skill-editor__area"
              aria-label={tab === 'skill' ? 'SKILL.md' : 'reference.md'}
              spellCheck={false}
              value={tab === 'skill' ? skillMd : referenceMd}
              onChange={event => {
                const next = event.target.value;
                if (tab === 'skill') setSkillMd(next);
                else setReferenceMd(next);
              }}
            />
            <p className="skill-editor__hint">{t('skills.editHint')}</p>
          </>
        ) : null}
      </div>
    </KimiDialog>
  );
}
