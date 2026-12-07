import { describe, expect, it } from 'vitest';
import { t } from '../../src/i18n';
import {
  DEFAULT_PENDING_PHASE,
  orbSpeedScale,
  pendingPhaseForNode,
  readCssTimeMs,
} from '../../src/lib/pendingOrb';

/**
 * Фаза ожидания — единственный визуальный сигнал «что делает граф» (подписи
 * нет), поэтому маппинг `hop → режим орба` — контракт, а не украшение: тест
 * держит и семантику режимов, и запас прочности на неизвестном узле.
 */
describe('pendingPhaseForNode', () => {
  it.each([
    ['researcher', 'searching'],
    ['formatter', 'composing'],
    ['critic', 'shaping'],
    ['supervisor', 'weaving'],
    ['parallel_workers', 'connecting'],
    ['coder', 'solving'],
  ])('%s → %s', (node, state) => {
    expect(pendingPhaseForNode(node).state).toBe(state);
  });

  it('falls back to the neutral phase before any hop and for an unknown node', () => {
    expect(pendingPhaseForNode(null)).toEqual(DEFAULT_PENDING_PHASE);
    // Новый узел на бэкенде не должен гасить индикатор в пустой бокс.
    expect(pendingPhaseForNode('node_from_a_newer_backend')).toEqual(DEFAULT_PENDING_PHASE);
  });

  /**
   * Regression: `NODE_PHASES[node]` шёл по цепочке прототипов, и `node="constructor"`
   * из SSE возвращал `Object` — truthy, поэтому `?? DEFAULT` не срабатывал. Орб
   * получал функцию вместо фазы, а подпись `role="status"` пропадала молча.
   */
  it.each(['constructor', '__proto__', 'toString', 'valueOf', 'hasOwnProperty'])(
    'ignores the inherited property %s',
    node => {
      expect(pendingPhaseForNode(node)).toEqual(DEFAULT_PENDING_PHASE);
    }
  );

  it('returns only phases with a translated label', () => {
    const nodes = [
      'context_enricher_continuation',
      'context_enricher_weaving',
      'intent_classifier',
      'attachment_selection',
      'memory_mutation',
      'identity_reply',
      'supervisor',
      'researcher',
      'coder',
      'analyst',
      'parallel_workers',
      'critic',
      'quality_revision',
      'formatter',
    ];
    for (const node of nodes) {
      const { label } = pendingPhaseForNode(node);
      // `t` вернул бы сам ключ, если бы перевод потерялся.
      expect(t(label), label).not.toBe(label);
    }
  });
});

/**
 * Темп режима: `solving` — пресет `rubik`, в котором `solveCycle` крутит РОВНО
 * ОДИН слой куба за слот. С запечённой `speed` 1.82 слот длится ≈0.23 с и на
 * 64 px читается как рябь, а не как «собираю кубик» — отсюда поправка темпа.
 */
describe('orbSpeedScale', () => {
  it('slows only the rubik preset (solving)', () => {
    expect(orbSpeedScale('solving')).toBeLessThan(1);
    expect(orbSpeedScale('solving')).toBeGreaterThan(0);
  });

  it('leaves every other mode at the library tuning', () => {
    for (const state of [
      'working',
      'weaving',
      'connecting',
      'searching',
      'composing',
      'shaping',
    ] as const) {
      expect(orbSpeedScale(state), state).toBe(1);
    }
  });
});

describe('readCssTimeMs', () => {
  it('parses ms and s tokens', () => {
    expect(readCssTimeMs('150ms', 999)).toBe(150);
    expect(readCssTimeMs(' 0.28s ', 999)).toBeCloseTo(280, 6);
  });

  it('falls back when the custom property did not resolve (jsdom)', () => {
    expect(readCssTimeMs('', 150)).toBe(150);
    expect(readCssTimeMs('auto', 150)).toBe(150);
    expect(readCssTimeMs('0ms', 150)).toBe(150);
  });
});
