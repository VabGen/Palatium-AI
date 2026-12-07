/**
 * "Установить" для коннектора — честный экран требований (ADR-0043 S3).
 *
 * Коннектор нельзя «включить» кнопкой: его запускает MCP-сервер, а серверу нужен OAuth-клиент
 * Google/Entra (или данные ящика). Кнопка, которая врёт «устанавливаю…» и оставляет карточку
 * прежней, — худший вариант: человек не понимает, чего ждать. Поэтому диалог называет ровно
 * то, чего не хватает, даёт скопировать имена ключей и перепроверяет реестр.
 *
 * Почему нельзя ввести ключи здесь: секрет развёртывания — не поле пользователя (ADR-0043,
 * блокер S3). Когда владелец решит, где живут секреты, сюда придёт форма, а не подделка.
 */
import { useState } from 'react';
import toast from 'react-hot-toast';
import { KimiDialog } from './KimiDialog';
import { IconCopy } from '../icons/kimiStroke';
import { t } from '../i18n';
import type { PluginItem } from '../lib/pluginCatalog';

export type PluginInstallDialogProps = {
  /** Коннектор, на карточке которого нажали «Установить»; `null` — диалог закрыт. */
  plugin: PluginItem | null;
  checking: boolean;
  onCheck: () => void;
  onClose: () => void;
  /** Подключился после проверки — карточка теперь «Использовать». */
  onUse: (plugin: PluginItem) => void;
};

export function PluginInstallDialog({
  plugin,
  checking,
  onCheck,
  onClose,
  onUse,
}: PluginInstallDialogProps) {
  const [copied, setCopied] = useState<string>('');

  if (!plugin) return null;

  const hasDeploymentKey = plugin.missingCredentials.some(item => item.kind === 'deployment');
  const hasAccountKey = plugin.missingCredentials.some(item => item.kind === 'account');

  const copyKey = (key: string) => {
    void navigator.clipboard
      ?.writeText(key)
      .then(() => {
        setCopied(key);
        toast.success(t('plugins.install.copied'));
      })
      .catch(() => toast.error(t('plugins.install.copyFailed')));
  };

  const footer = plugin.installed ? (
    <>
      <button type="button" className="kimi-btn kimi-btn--ghost" onClick={onClose}>
        {t('plugins.install.close')}
      </button>
      <button
        type="button"
        className="kimi-btn kimi-btn--primary"
        onClick={() => onUse(plugin)}
        data-autofocus
      >
        {t('plugins.use')}
      </button>
    </>
  ) : (
    <>
      <button type="button" className="kimi-btn kimi-btn--ghost" onClick={onClose}>
        {t('plugins.install.close')}
      </button>
      <button
        type="button"
        className="kimi-btn kimi-btn--primary"
        onClick={onCheck}
        disabled={checking}
        data-autofocus
      >
        {checking ? t('plugins.install.checking') : t('plugins.install.check')}
      </button>
    </>
  );

  return (
    <KimiDialog
      open
      title={t('plugins.install.title', { name: plugin.name })}
      description={plugin.description}
      closeLabel={t('plugins.install.close')}
      onClose={onClose}
      size="md"
      footer={footer}
    >
      <div className="plugin-install">
        {plugin.installed ? (
          <p className="plugin-install__ready" role="status">
            {t('plugins.install.ready', { name: plugin.name })}
          </p>
        ) : (
          <p className="plugin-install__note" role="status">
            {t('plugins.install.notConfigured')}
          </p>
        )}

        {plugin.missingCredentials.length > 0 ? (
          <section className="plugin-install__section" aria-label={t('plugins.install.needs')}>
            <h3 className="plugin-install__heading">{t('plugins.install.needs')}</h3>
            <ul className="plugin-install__list">
              {plugin.missingCredentials.map(credential => (
                <li key={credential.key} className="plugin-install__row">
                  <div className="plugin-install__row-main">
                    <code className="plugin-install__key">{credential.key}</code>
                    <span className="plugin-install__purpose">{credential.purpose}</span>
                  </div>
                  <span className="plugin-install__badge">
                    {credential.kind === 'account'
                      ? t('plugins.install.kindAccount')
                      : t('plugins.install.kindDeployment')}
                  </span>
                  <button
                    type="button"
                    className="plugin-install__copy icon-hover"
                    aria-label={t('plugins.install.copy', { key: credential.key })}
                    title={t('plugins.install.copy', { key: credential.key })}
                    onClick={() => copyKey(credential.key)}
                  >
                    <IconCopy size={14} />
                  </button>
                  {copied === credential.key ? (
                    <span className="plugin-install__copied">{t('plugins.install.copied')}</span>
                  ) : null}
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {plugin.scopes.length > 0 ? (
          <section className="plugin-install__section" aria-label={t('plugins.install.scopes')}>
            <h3 className="plugin-install__heading">{t('plugins.install.scopes')}</h3>
            <ul className="plugin-install__scopes">
              {plugin.scopes.map(scope => (
                <li key={scope} className="plugin-install__scope">
                  <code>{scope}</code>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {!plugin.installed && hasDeploymentKey ? (
          <p className="plugin-install__hint">{t('plugins.install.hintDeployment')}</p>
        ) : null}
        {!plugin.installed && hasAccountKey ? (
          <p className="plugin-install__hint">{t('plugins.install.hintAccount')}</p>
        ) : null}
      </div>
    </KimiDialog>
  );
}
