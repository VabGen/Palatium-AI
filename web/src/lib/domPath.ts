/**
 * Проверки «событие пришло изнутри узла» для интерфейса, который может жить
 * в Shadow DOM.
 *
 * Зачем не `node.contains(event.target)`: на границе shadow root браузер
 * ретаргетит `target` на хост-элемент. Слушатель на `document` поэтому видит
 * `<palatium-assistant>` вместо кнопки, по которой щёлкнули, и `contains`
 * отвечает «снаружи». Меню закрывалось от клика по самому себе, а поповер
 * «Get App» — от нажатия на собственную строку.
 *
 * `composedPath()` перечисляет реальные узлы пути (включая узлы внутри shadow
 * tree) и не зависит от ретаргетинга, поэтому работает одинаково в обоих
 * деревьях.
 */
export function eventInsideNode(event: Event, node: Node | null | undefined): boolean {
  if (!node) return false;
  return composedPath(event).includes(node);
}

/** То же, но по селектору: «клик пришёл в один из этих элементов». */
export function eventInsideSelector(event: Event, selector: string): boolean {
  return composedPath(event).some(node => node instanceof Element && node.matches(selector));
}

function composedPath(event: Event): EventTarget[] {
  return typeof event.composedPath === 'function' ? event.composedPath() : [];
}
