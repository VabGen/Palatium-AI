/**
 * Текст ошибки для человека: наши технические имена остаются в консоли.
 *
 * Контракт продукта (docs/internal-vocabulary.md, 055): пользователь читает
 * причину и следующее действие, а не идентификаторы реализации — `sedToken`,
 * `localStorage`, `SedContext`, имя события, миллисекунды таймаута, путь к
 * модулю. Такие строки появляются не из злого умысла: их пишет тот, кто чинит
 * код, и он же видит интерфейс. Гейт ниже — код, а не просьба в комментарии
 * (020): любой текст, уходящий в интерфейс, проходит через эту функцию.
 *
 * Диагностику не теряем: скрытый оригинал печатается в консоль, поэтому
 * разработчик видит причину, а пользователь — формулировку каталога.
 */

/**
 * Маркеры служебного текста. Список — presentation dictionary, а не чёрный
 * список фраз: он ловит имена полей/протоколов, которые не должны звучать
 * в интерфейсе, в каком бы окружении их ни прислали (клиент, сервер, host).
 */
const INTERNAL_MARKERS: readonly RegExp[] = [
  /\bsedToken\b/i,
  /\blocalStorage\b/i,
  /\bsessionStorage\b/i,
  /\bSedContext\b/i,
  /\bsetContext\s*\(/i,
  /\borgId\b/i,
  /\btenantId\b/i,
  /\bscope\./i,
  /\bdev-token\b/i,
  /\bdev token\b/i,
  /\baccess[- ]токен\b/i,
  /\baccess[- ]token\b/i,
  /\bJWT\b/,
  /\bprod\/preview\b/i,
  /\bstandalone\b/i,
  /\bhost mode\b/i,
  /\bhost\b/i,
  /\bхост\b/i,
  /\bNaN\b/,
  /\bundefined\b/,
  /\bnull\b/,
  /\bstate=\w+/i,
  /\battachment\s+[0-9a-f]{8}/i,
  /\bTraceback\b/,
  /\bat\s+\w+\s+\(.*:\d+:\d+\)/,
  /\b\d{3,5}\s*ms\b/i,
  // Путь к модулю (`src/api/client.ts`), а не имя пользовательского файла (`report.py`).
  /[\\/][\w.-]+\.(tsx?|py|mjs)\b/,
];

/** Есть ли в строке служебный идентификатор, который нельзя показывать человеку. */
export function leaksInternalDetail(text: string): boolean {
  return INTERNAL_MARKERS.some(marker => marker.test(text));
}

/**
 * Безопасная форма произвольного текста ошибки (серверный `detail`, сообщение
 * исключения). Служебный текст заменяется формулировкой `fallback` и уходит в
 * консоль — оригинал нужен разработчику, а не человеку в интерфейсе.
 */
export function userFacingText(text: string | null | undefined, fallback: string): string {
  const trimmed = (text ?? '').trim();
  if (!trimmed) return fallback;
  if (!leaksInternalDetail(trimmed)) return trimmed;
  console.warn('[palatium] internal error detail hidden from the user:', trimmed);
  return fallback;
}

/** То же для брошенного значения: `Error`, строка или что-то ещё. */
export function userFacingErrorText(err: unknown, fallback: string): string {
  if (err instanceof Error) return userFacingText(err.message, fallback);
  if (typeof err === 'string') return userFacingText(err, fallback);
  return fallback;
}
