/**
 * The per-turn pin list is shared by three entry points (composer chips, the nested `+`
 * menu, the catalog's "Попробовать" toast). These are the rules they must agree on; a
 * fourth pin is refused with `limit` everywhere, and a click on a pinned skill in the menu
 * is a toggle, never a second copy.
 */

import { describe, expect, it } from 'vitest';

import { addSkillPin, toggleSkillPin, type SkillPin } from '../../src/lib/skillPins';

const LIMIT = 3;
const EMPTY: readonly SkillPin[] = [];

describe('skill pins', () => {
  it('appends one pin carrying the catalogue area glyph', () => {
    const outcome = addSkillPin(
      EMPTY,
      'quarterly-report',
      { name: 'quarterly-report', category: 'documents' },
      LIMIT
    );

    expect(outcome.status).toBe('added');
    expect(outcome.pins).toEqual([
      { name: 'quarterly-report', label: 'quarterly-report', category: 'documents' },
    ]);
  });

  it('falls back to the neutral glyph when the catalogue has no entry', () => {
    const outcome = addSkillPin(EMPTY, 'unknown-skill', undefined, LIMIT);

    expect(outcome.status).toBe('added');
    expect(outcome.pins[0]).toEqual({
      name: 'unknown-skill',
      label: 'unknown-skill',
      category: null,
    });
  });

  it('keeps an already pinned skill as it is instead of duplicating it', () => {
    const pins: readonly SkillPin[] = [{ name: 'a', label: 'a', category: 'documents' }];

    const outcome = addSkillPin(pins, 'a', { name: 'a', category: 'planning' }, LIMIT);

    expect(outcome.status).toBe('already');
    expect(outcome.pins).toBe(pins);
  });

  it('refuses the pin past the limit and leaves the list untouched', () => {
    const pins: readonly SkillPin[] = [
      { name: 'a', label: 'a' },
      { name: 'b', label: 'b' },
      { name: 'c', label: 'c' },
    ];

    const outcome = addSkillPin(pins, 'd', undefined, LIMIT);

    expect(outcome.status).toBe('limit');
    expect(outcome.pins).toBe(pins);
  });

  it('toggles a pinned skill out of the menu selection', () => {
    const pins: readonly SkillPin[] = [
      { name: 'a', label: 'a' },
      { name: 'b', label: 'b' },
    ];

    const outcome = toggleSkillPin(pins, 'a', { name: 'a' }, LIMIT);

    expect(outcome.status).toBe('removed');
    expect(outcome.pins).toEqual([{ name: 'b', label: 'b' }]);
  });

  it('adds from the menu when the skill is not pinned yet', () => {
    const outcome = toggleSkillPin(EMPTY, 'a', { name: 'a', category: 'analysis' }, LIMIT);

    expect(outcome.status).toBe('added');
    expect(outcome.pins[0]?.category).toBe('analysis');
  });

  it('refuses the menu click at the limit instead of silently dropping a pin', () => {
    const pins: readonly SkillPin[] = [
      { name: 'a', label: 'a' },
      { name: 'b', label: 'b' },
      { name: 'c', label: 'c' },
    ];

    const outcome = toggleSkillPin(pins, 'd', undefined, LIMIT);

    expect(outcome.status).toBe('limit');
    expect(outcome.pins).toBe(pins);
  });
});
