/**
 * Диалог карточки коннектора: почему кнопка такая, какая есть (ADR-0043 S3/S4.0).
 *
 * Коннектор нельзя «включить» кнопкой: его запускает MCP-сервер, серверу нужен OAuth-клиент
 * Google/Entra, а пользователю — пройти вход у провайдера. Кнопка, которая врёт
 * «устанавливаю…» и оставляет карточку прежней, — худший вариант: человек не понимает,
 * чего ждать. Поэтому диалог называет ровно то, чего не хватает, и не притворяется, что
 * может это исправить.
 *
 * Три ветки вместо одной:
 *  * `unavailable` — настройку выполняет администратор развёртывания; администратору
 *    показываются имена ключей (сервер отдаёт их только ему), пользователю — нет;
 *  * `sign_in` / `reconnect` — клиент есть, не хватает входа пользователя. Кнопка —
 *    «Войти через Google/Microsoft»: `POST /connect` отдаёт URL согласия, браузер уходит
 *    к провайдеру, возврат приходит на `/callback` и UI читает `connector_status`;
 *  * `connect_account` — ящик вводит сам пользователь; бэкенд формы готов (S4.3),
 *    но ввод в этом диалоге ещё не поставляется (S4.3b).
 *
 * «Проверить снова» остаётся там, где причина неизвестна человеку (администратор мог
 * только что задать ключи) или ждёт администратора: перечитывание каталога — единственный
 * честный способ это заметить. Там, где действие — вход, кнопка одна и делает то, что
 * обещает.
 */
import { useState } from 'react';
import toast from 'react-hot-toast';
import { KimiDialog } from './KimiDialog';
import { IconCopy } from '../icons/kimiStroke';
import { t } from '../i18n';
import type { PluginItem } from '../lib/pluginCatalog';

export type PluginInstallDialogProps = {
  /** Карточка, на кнопке которой нажали; `null` — диалог закрыт. */
  plugin: PluginItem | null;
  checking: boolean;
  /** Идёт запрос authorize URL: кнопка входа не должна нажиматься дважды. */
  connecting: boolean;
  onCheck: () => void;
  onClose: () => void;
  /** Подключился после проверки — карточка теперь «Использовать». */
  onUse: (plugin: PluginItem) => void;
  /** Уйти на страницу согласия провайдера (S4.1). */
  onConnect: (plugin: PluginItem) => void;
};

/** Название провайдера для текста кнопки: пользователь должен знать, куда идёт. */
function providerLabel(provider: PluginItem['provider']): string {
  if (provider === 'google') return t('plugins.provider.google');
  if (provider === 'microsoft') return t('plugins.provider.microsoft');
  return t('plugins.provider.account');
}

/** Строка состояния: одно предложение, объясняющее именно это действие. */
function stateNote(plugin: PluginItem): string {
  switch (plugin.action) {
    case 'unavailable':
      /* Две разные причины: нет клиента у администратора — или аккаунт уже подключён,
         а сервер инструмента ещё не опубликован. Вторая — не «недоступно навсегда». */
      return plugin.connection === 'connected'
        ? t('plugins.serverPending')
        : t('plugins.adminOnly');
    case 'sign_in':
      return `${t('plugins.install.signInNote')} ${t('plugins.install.redirectNote', {
        provider: providerLabel(plugin.provider),
      })}`;
    case 'reconnect':
      return `${t('plugins.install.reconnectNote')} ${t('plugins.install.redirectNote', {
        provider: providerLabel(plugin.provider),
      })}`;
    case 'connect_account':
      return `${t('plugins.install.accountNote')} ${t('plugins.install.pendingAccount')}`;
    case 'use':
      return t('plugins.install.ready', { name: plugin.name });
  }
}

export function PluginInstallDialog({
  plugin,
  checking,
  connecting,
  onCheck,
  onClose,
  onUse,
  onConnect,
}: PluginInstallDialogProps) {
  const [copied, setCopied] = useState<string>('');

  if (!plugin) return null;

  const hasDeploymentKey = plugin.missingCredentials.some(item => item.kind === 'deployment');
  const hasAccountKey = plugin.missingCredentials.some(item => item.kind === 'account');
  /** Вход у провайдера — единственное действие, которое реально подключает аккаунт. */
  const canSignIn = plugin.action === 'sign_in' || plugin.action === 'reconnect';
  /* Ящик вводит сам пользователь; бэкенд принимает форму (S4.3), но поля в диалоге
     ещё не поставляются (S4.3b). Кнопка, которая «проверяет» и ничего не меняет,
     врала бы: честнее «Скоро» и выключенная кнопка. */
  const mailboxFormPending = plugin.action === 'connect_account';

  const copyKey = (key: string) => {
    void navigator.clipboard
      ?.writeText(key)
      .then(() => {
        setCopied(key);
        toast.success(t('plugins.install.copied'));
      })
      .catch(() => toast.error(t('plugins.install.copyFailed')));
  };

  const footer = (
    <>
      <button type="button" className="kimi-btn kimi-btn--ghost" onClick={onClose}>
        {t('plugins.install.close')}
      </button>
      {plugin.action === 'use' ? (
        <button
          type="button"
          className="kimi-btn kimi-btn--primary"
          onClick={() => onUse(plugin)}
          data-autofocus
        >
          {t('plugins.use')}
        </button>
      ) : canSignIn ? (
        <button
          type="button"
          className="kimi-btn kimi-btn--primary"
          onClick={() => onConnect(plugin)}
          disabled={connecting}
          data-autofocus
        >
          {connecting
            ? t('plugins.install.connecting')
            : t('plugins.install.continueProvider', {
                provider: providerLabel(plugin.provider),
              })}
        </button>
      ) : mailboxFormPending ? (
        <button type="button" className="kimi-btn kimi-btn--primary" disabled data-autofocus>
          {t('plugins.soon')}
        </button>
      ) : (
        <button
          type="button"
          className="kimi-btn kimi-btn--primary"
          onClick={onCheck}
          disabled={checking}
          data-autofocus
        >
          {checking ? t('plugins.install.checking') : t('plugins.install.check')}
        </button>
      )}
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
        <p
          className={plugin.action === 'use' ? 'plugin-install__ready' : 'plugin-install__note'}
          role="status"
        >
          {stateNote(plugin)}
        </p>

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

        {hasDeploymentKey ? (
          <p className="plugin-install__hint">{t('plugins.install.hintDeployment')}</p>
        ) : null}
        {hasAccountKey ? (
          <p className="plugin-install__hint">{t('plugins.install.hintAccount')}</p>
        ) : null}
      </div>
    </KimiDialog>
  );
}
