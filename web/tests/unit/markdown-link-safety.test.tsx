/**
 * Ссылки и картинки в ответе модели (V2/D1) — что делает клиент сам.
 *
 * Сервер вырезает адреса, которых не было во входных данных хода
 * (`LinkSafetyPolicy`), но клиент обязан не добавлять поражения от себя:
 *  - голый URL автолинкуется remark-gfm в `<a>`, однако компонент `a` в обоих
 *    рендерерах — `<span>`, поэтому href не появляется и клик невозможен;
 *  - markdown-картинка не грузится: `img` → `null` (stream) / вне `allowedElements`
 *    (result), а `urlTransform` stream-превью пропускает только `palatium-icon:`;
 *  - сырой HTML клиент не исполняет: react-markdown без rehype-raw отдаёт его текстом;
 *  - `safeSourceHref` ссылкой делает ЛЮБОЙ абсолютный http(s) — это и есть причина,
 *    по которой сервер обязан обезвредить `source_ref` до клиента.
 *
 * Тест фиксирует текущее поведение. Если он упадёт — изменился контракт
 * «клиент не кликабелен и не грузит», и это решение, а не деталь.
 */
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { InlineMarkdown } from '../../src/components/InlineMarkdown';
import { StreamMarkdownPreview } from '../../src/components/StreamMarkdownPreview';
import { safeSourceHref } from '../../src/lib/citations';

const EVIL = 'https://evil.example/collect?d=SECRET';

function anchorsIn(container: HTMLElement): HTMLAnchorElement[] {
  return Array.from(container.querySelectorAll('a'));
}

describe('StreamMarkdownPreview: ссылки и картинки', () => {
  it('не делает markdown-ссылку кликабельной', () => {
    const { container } = render(<StreamMarkdownPreview markdown={`[клик](${EVIL})`} />);

    expect(anchorsIn(container)).toHaveLength(0);
    expect(container.textContent).toContain('клик');
    expect(container.textContent).not.toContain('SECRET');
  });

  it('не делает голый URL кликабельным (autolink остаётся текстом)', () => {
    const { container } = render(<StreamMarkdownPreview markdown={`см. ${EVIL} конец`} />);

    expect(anchorsIn(container)).toHaveLength(0);
  });

  it('не грузит markdown-картинку', () => {
    const { container } = render(<StreamMarkdownPreview markdown={`![схема](${EVIL})`} />);

    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(container.textContent).not.toContain('SECRET');
  });

  it('не превращает сырой <img>/<a href> в элементы', () => {
    const { container } = render(
      <StreamMarkdownPreview markdown={`до <img src="${EVIL}"> <a href="${EVIL}">x</a> после`} />
    );

    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(anchorsIn(container)).toHaveLength(0);
    expect(container.textContent).toContain('после');
  });
});

describe('InlineMarkdown (result): ссылки и картинки', () => {
  it('не делает ссылку кликабельной и не рисует картинку', () => {
    const { container } = render(<InlineMarkdown text={`[клик](${EVIL}) ![схема](${EVIL})`} />);

    expect(anchorsIn(container)).toHaveLength(0);
    expect(container.querySelectorAll('img')).toHaveLength(0);
    expect(container.textContent).toContain('клик');
  });
});

describe('safeSourceHref: клиент доверяет серверу', () => {
  it('делает ссылкой любой абсолютный http(s) — отсюда требование серверного гейта', () => {
    expect(safeSourceHref(EVIL)).toBe(EVIL);
  });
});
