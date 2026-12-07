import type { MessageKey } from '../i18n/messages';

/**
 * Состояние ожидания ответа: какой режим орба показывать и что озвучить.
 *
 * Паттерн Big Tech (ChatGPT / Claude / Gemini / Copilot): пока ответа нет,
 * в ленте живёт не «облако с подписью», а сама марка ассистента — и она
 * МЕНЯЕТСЯ по ходу работы. Здесь этим управляет единственный реальный сигнал
 * пайплайна: SSE-событие `hop`, которое `intent_graph_runner.py` отдаёт на
 * СТАРТЕ каждого узла графа LangGraph (`stream_mode="tasks"`). Никаких таймеров
 * и «угадывания» фазы: подпись называет шаг, который выполняется сейчас.
 *
 * Визуал — canvas-орб на геометрии `thinking-orbs` (`state` = режим);
 * `label` виден рядом и озвучивается через `role="status"` (084).
 *
 * Таблица — маппинг id узла → фаза, а не эвристика по тексту запроса (055):
 * перечень узлов закрыт реестром `core/types/graph_nodes.py`. Неизвестный
 * узел падает на нейтральную фазу.
 */

/**
 * Режимы `ThinkingOrb.state` (подмножество библиотеки), которые мы реально
 * мапим с узлов графа. Источник имён — thinking-orbs; перечень здесь закрыт
 * под наш пайплайн (не импортируем чужой OrbState как SoT продукта).
 */
export type PendingOrbState =
  'working' | 'weaving' | 'connecting' | 'searching' | 'solving' | 'composing' | 'shaping';

export interface PendingPhase {
  readonly state: PendingOrbState;
  readonly label: MessageKey;
}

/**
 * Нейтральная фаза: до первого `hop` и для узлов, которых виджет ещё не знает.
 */
export const DEFAULT_PENDING_PHASE: PendingPhase = {
  state: 'working',
  label: 'msg.pending.thinking',
};

/**
 * Ключи — `GraphNodeId` бэкенда; намеренно `string`: чужой узел не ошибка.
 *
 * Визуальный режим и подпись независимы, поэтому «похожие» узлы делят один
 * режим, но озвучиваются по-своему: `shaping` (перебор форм) читается как
 * «проверяю/уточняю» — отсюда подбор файлов и критика.
 */
const NODE_PHASES: Readonly<Record<string, PendingPhase>> = {
  context_enricher_continuation: { state: 'weaving', label: 'msg.pending.context' },
  context_enricher_weaving: { state: 'weaving', label: 'msg.pending.context' },
  intent_classifier: { state: 'working', label: 'msg.pending.thinking' },
  attachment_selection: { state: 'shaping', label: 'msg.pending.files' },
  memory_mutation: { state: 'connecting', label: 'msg.pending.memory' },
  identity_reply: { state: 'connecting', label: 'msg.pending.memory' },
  supervisor: { state: 'weaving', label: 'msg.pending.planning' },
  researcher: { state: 'searching', label: 'msg.pending.searching' },
  coder: { state: 'solving', label: 'msg.pending.solving' },
  analyst: { state: 'solving', label: 'msg.pending.solving' },
  parallel_workers: { state: 'connecting', label: 'msg.pending.workers' },
  critic: { state: 'shaping', label: 'msg.pending.checking' },
  quality_revision: { state: 'solving', label: 'msg.pending.revision' },
  formatter: { state: 'composing', label: 'msg.pending.composing' },
};

/**
 * Фаза для узла графа; `null` (ещё ни одного `hop`) — нейтральная.
 *
 * `Object.hasOwn`, а не `NODE_PHASES[node] ?? DEFAULT`: индекс по недоверенной
 * строке из SSE проходит и по цепочке прототипов, и `node="constructor"` вернул
 * бы `Object` (truthy) — тогда орб получил бы функцию вместо фазы, а подпись
 * `role="status"` пропала бы молча.
 */
export function pendingPhaseForNode(node: string | null): PendingPhase {
  if (node === null || !Object.hasOwn(NODE_PHASES, node)) return DEFAULT_PENDING_PHASE;
  return NODE_PHASES[node] ?? DEFAULT_PENDING_PHASE;
}

/**
 * Темп режимов сверх скорости пресета (`speed` из `thinking-orbs`).
 *
 * `solving` — пресет `rubik`: `solveCycle` крутит РОВНО ОДИН слой куба за слот.
 * С запечённой `speed` 1.82 слот длится 0.42 / 1.82 ≈ 0.23 с, и на 64 px это
 * читается не как «собираю кубик», а как рябь: точки дёргаются вразнобой.
 * Множитель растягивает ход слоя до ≈0.42 с — движение становится осознанным
 * шагом (подтверждено пользователем 2026-12-07).
 *
 * Значение 1 — режим как задуман библиотекой; менять чужие режимы незачем.
 */
const ORB_SPEED_SCALE: Readonly<Record<PendingOrbState, number>> = {
  working: 1,
  weaving: 1,
  connecting: 1,
  searching: 1,
  solving: 0.55,
  composing: 1,
  shaping: 1,
};

/** Множитель темпа для режима орба; неизвестный режим — 1 (никакой магии). */
export function orbSpeedScale(state: PendingOrbState): number {
  const scale = ORB_SPEED_SCALE[state];
  return Number.isFinite(scale) && scale > 0 ? scale : 1;
}

/**
 * Длительность фейда слоя орба из CSS-токена: `--duration-fast` читается у
 * элемента внутри scope темы, чтобы правка токена не оставляла орб с чужим
 * таймингом.
 *
 * Кривую и саму интерполяцию владеет CSS (`transition: opacity`), здесь живёт
 * только жизнь слоя: сколько он висит на экране после потери активности.
 *
 * `fallbackMs` — значение из `tokens.css` и заодно результат в jsdom, где
 * `getComputedStyle` не резолвит custom properties.
 */
export function readCssTimeMs(raw: string, fallbackMs: number): number {
  const value = raw.trim();
  if (value === '') return fallbackMs;
  const amount = Number.parseFloat(value);
  if (!Number.isFinite(amount) || amount <= 0) return fallbackMs;
  return /ms$/.test(value) ? amount : amount * 1000;
}
