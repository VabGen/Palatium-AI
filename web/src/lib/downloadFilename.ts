/**
 * Имя файла из `Content-Disposition`.
 *
 * Сервер (`documents.py::_content_disposition`) шлёт оба варианта сразу: ASCII
 * `filename="…"` и RFC 5987 `filename*=UTF-8''…`. Для русского заголовка ASCII-ветка
 * вырождается в `palatium-answer.xlsx` (в ней остаются только ASCII-символы), и старая
 * регулярка брала именно её: файл на диске назывался не так, как тот же файл в полке
 * вложений (`Сравнение-тарифов.xlsx`). Поэтому приоритет — `filename*`.
 */

/** `charset'lang'value` → декодированное значение; `null`, если формат/percent битые. */
function decodeExtendedValue(raw: string): string | null {
  const trimmed = raw.trim().replace(/^["']|["']$/g, '');
  const parsed = /^([\w-]*)'([^']*)'(.*)$/.exec(trimmed);
  const encoded = parsed ? parsed[3] : trimmed;
  if (!encoded) return null;
  try {
    return decodeURIComponent(encoded);
  } catch {
    return null;
  }
}

/** Имя не должно выйти за пределы каталога загрузок и не должно содержать управляющих байт. */
function sanitizeFilename(name: string): string {
  const tail = name.split(/[\\/]/).pop() ?? '';
  // eslint-disable-next-line no-control-regex
  return tail.replace(/[\u0000-\u001f]/g, '').trim();
}

export function downloadFilename(disposition: string | null, fallback: string): string {
  if (!disposition) return fallback;

  const extended = /filename\*\s*=\s*([^;]+)/i.exec(disposition);
  const decoded = extended ? decodeExtendedValue(extended[1]) : null;
  if (decoded) {
    const clean = sanitizeFilename(decoded);
    if (clean) return clean;
  }

  const plain = /filename\s*=\s*("([^"]*)"|[^;]+)/i.exec(disposition);
  const ascii = plain ? (plain[2] ?? plain[1]) : null;
  const clean = ascii ? sanitizeFilename(ascii) : '';
  return clean || fallback;
}
