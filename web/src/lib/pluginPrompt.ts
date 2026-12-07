/**
 * "Использовать" для документного инструмента — просьба о носителе, а не выдуманный
 * переключатель (ADR-0043 S3 → A2).
 *
 * Документный инструмент нечего «включать»: сервер рендерит ответ в названном носителе,
 * когда пользователь называет его вместе с глаголом доставки (`requested_carriers` в
 * `domain/content/export_request.py`). Значит, честное действие кнопки — положить эту
 * просьбу в composer, а задачу пользователь допишет сам.
 *
 * Второй клик по другому инструменту не склеивает две просьбы («PDF … Word» дал бы
 * запрос с двумя носителями и неопределённым файлом), а заменяет уже вставленную.
 */

type CarrierDraft = { empty: string; suffix: string };

/** Plugin id → как звучит просьба об этом носителе. */
const CARRIER_BY_PLUGIN: Record<string, CarrierDraft> = {
  pdf: { empty: 'Оформи ответ в PDF: ', suffix: ' — оформи в PDF' },
  word: { empty: 'Оформи ответ в Word: ', suffix: ' — оформи в Word' },
  excel: { empty: 'Сделай таблицу в Excel: ', suffix: ' — оформи в Excel' },
};

const DRAFTS: readonly CarrierDraft[] = Object.values(CARRIER_BY_PLUGIN);

/** True for the three document tools; false for every connector (they have no carrier). */
export function isCarrierPlugin(pluginId: string): boolean {
  return pluginId in CARRIER_BY_PLUGIN;
}

/**
 * Отрезает уже вставленный хвост-просьбу («… — оформи в Word»), если он есть.
 *
 * Просьба живёт в двух формах: началом пустого composer («Оформи ответ в Word: …») и
 * хвостом к своей задаче («… — оформи в Word»). Обе узнаются по точному тексту, поэтому
 * замена не трогает слова пользователя.
 */
function stripCarrierSuffix(text: string): string | null {
  for (const draft of DRAFTS) {
    const suffix = draft.suffix.trim();
    if (text.endsWith(suffix)) return text.slice(0, text.length - suffix.length).trimEnd();
  }
  return null;
}

function replaceCarrier(body: string, target: CarrierDraft): string | null {
  for (const draft of DRAFTS) {
    const prefix = draft.empty.trim();
    if (!body.startsWith(prefix)) continue;
    const rest = body.slice(prefix.length).trimStart();
    /* Оба хвоста сразу: «PDF: … — оформи в Word» — это две нажатые кнопки, а не текст. */
    return `${target.empty}${stripCarrierSuffix(rest) ?? rest}`;
  }
  const withoutSuffix = stripCarrierSuffix(body);
  return withoutSuffix === null ? null : `${withoutSuffix} ${target.suffix.trim()}`;
}

/**
 * Текст, который кладётся в composer при нажатии «Использовать».
 *
 * Пустой composer → просьба-начало, которую пользователь дописывает задачей.
 * Заполненный → хвост, чтобы его собственный текст остался первым и не был затёрт.
 * `null` для коннектора: у него нет носителя, и подсказка-шаблон обещала бы вызов,
 * которого это развёртывание сделать не может.
 */
export function pluginDraftFor(pluginId: string, existing: string): string | null {
  const carrier = CARRIER_BY_PLUGIN[pluginId];
  if (!carrier) return null;
  const body = existing.trim();
  if (!body) return carrier.empty;
  return replaceCarrier(body, carrier) ?? `${body}${carrier.suffix}`;
}
