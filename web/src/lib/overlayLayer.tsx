/**
 * Слой поверх интерфейса: поповеры, меню, модалки.
 *
 * Где он живёт — не косметика, а вопрос «есть ли у элементов стили». Виджет
 * держит CSS внутри shadow root (`adoptedStyleSheets`, см. `widget.tsx`), поэтому
 * панель, смонтированная в `document.body`, оказывается в light DOM — и правил
 * `.plugins-pop__menu`, `.project-menu__panel`, `.kimi-modal` для неё не существует.
 * Именно это видел человек: нативные рамки, склеенные подписи («GmailУстановить»),
 * дефолтный фокус-ринг и модалки, растёкшиеся поверх страницы.
 *
 * Обратная сторона — не тащить CSS в документ: стили виджета не должны течь на
 * страницу СЭД (это отдельный контракт изоляции, его проверяет режим «Leak check»
 * на стенде). Поэтому слой остаётся ВНУТРИ shadow root: те же классы получают те
 * же правила, host не затрагивается.
 *
 * В обычном light-DOM приложении (`npm run dev`) провайдера нет, и слой —
 * `document.body`, как было: поведение не меняется.
 */
import { createContext, use, type ReactNode } from 'react';

const OverlayLayerContext = createContext<HTMLElement | null>(null);

export function OverlayLayerProvider({
  container,
  children,
}: {
  container: HTMLElement;
  children: ReactNode;
}): ReactNode {
  return <OverlayLayerContext value={container}>{children}</OverlayLayerContext>;
}

/** Контейнер для порталов: слой виджета, если он объявлен, иначе `document.body`. */
export function useOverlayLayer(): HTMLElement {
  return use(OverlayLayerContext) ?? document.body;
}
