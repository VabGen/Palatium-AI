/**
 * Язык интерфейса: единственное место, где «быстрый» выбор (меню профиля)
 * доводится до того же состояния, что выбор в Settings → Appearance.
 *
 * Два владельца одного значения — преф в localStorage (`language`) и локаль в
 * runtime-store (`langOverride`) — обязаны меняться вместе: первый переживает
 * перезагрузку, второй перерисовывает `t()`. Если обновить только преф, UI
 * останется на старом языке до reload — это и выглядело как «не работает».
 */
import { getI18nLocale, resolveLanguage, type Language } from '../i18n';
import { setLangOverride } from '../runtime/store';
import {
  languageLocale,
  readSettingsPrefs,
  writeSettingsPrefs,
  type LanguagePreference,
} from './settingsPrefs';

/**
 * Языки, для которых реально есть словарь. Подписи — эндонимы: «Русский» и
 * «English» не переводятся, иначе человек не найдёт свой язык в списке.
 */
export const LANGUAGE_CHOICES: readonly { id: Language; label: string }[] = [
  { id: 'ru', label: 'Русский' },
  { id: 'en', label: 'English' },
];

/** Язык, который пользователь видит сейчас (`auto` разрешается по контексту). */
export function activeLanguage(): Language {
  const { language } = readSettingsPrefs();
  return language === 'auto' ? resolveLanguage(getI18nLocale()) : language;
}

/** Явный выбор языка: преф + локаль, синхронно, без перезагрузки. */
export function applyLanguage(language: Exclude<LanguagePreference, 'auto'>): void {
  const prefs = readSettingsPrefs();
  if (prefs.language !== language) writeSettingsPrefs({ ...prefs, language });
  setLangOverride(languageLocale(language));
}
