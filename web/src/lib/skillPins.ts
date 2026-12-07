/**
 * Per-turn skill pins (stage 4) — the pure part.
 *
 * The composer's chips, the nested `+` menu and the catalog's "Попробовать" toast all
 * change the same four-field list, and all of them must refuse the fourth pin with the
 * same words. Keeping the rule here means the three call sites cannot drift, and it can
 * be tested without mounting the shell.
 *
 * A pin is *turn state*, not a preference: nothing in this module persists or talks to
 * the server. The name it carries is the only thing sent with the request, so a chip that
 * names a skill the catalog no longer lists is still a legal pin — the backend resolves
 * it against the same catalog and drops it if it is removed.
 */

export type SkillPin = {
  name: string;
  label: string;
  category?: string | null;
};

/** What a pin needs from the catalog entry it was picked from. */
export type SkillPinSource = {
  name: string;
  category?: string | null;
};

export type PinOutcome =
  /** The pin was appended; `pins` is the new list. */
  | { status: 'added'; pins: readonly SkillPin[] }
  /** It was already pinned; the list is unchanged (not an error). */
  | { status: 'already'; pins: readonly SkillPin[] }
  /** The list is full; nothing changed and the caller should say why. */
  | { status: 'limit'; pins: readonly SkillPin[] };

export type ToggleOutcome =
  /** The pin was removed; `pins` is the new list. */
  | { status: 'removed'; pins: readonly SkillPin[] }
  | { status: 'added'; pins: readonly SkillPin[] }
  | { status: 'limit'; pins: readonly SkillPin[] };

/**
 * Append one pin unless it is already there or the turn is full.
 *
 * The category comes from the catalog entry when the caller has one, so the chip renders
 * the same area glyph as the card it was picked from; without an entry the chip falls back
 * to the neutral glyph instead of guessing an area.
 */
export function addSkillPin(
  pins: readonly SkillPin[],
  name: string,
  source: SkillPinSource | undefined,
  limit: number
): PinOutcome {
  if (pins.some(pin => pin.name === name)) return { status: 'already', pins };
  if (pins.length >= limit) return { status: 'limit', pins };
  return { status: 'added', pins: append(pins, name, source) };
}

/** Menu behaviour: a click on a pinned skill un-pins it, otherwise it behaves like `add`. */
export function toggleSkillPin(
  pins: readonly SkillPin[],
  name: string,
  source: SkillPinSource | undefined,
  limit: number
): ToggleOutcome {
  if (pins.some(pin => pin.name === name)) {
    return { status: 'removed', pins: pins.filter(pin => pin.name !== name) };
  }
  if (pins.length >= limit) return { status: 'limit', pins };
  return { status: 'added', pins: append(pins, name, source) };
}

function append(
  pins: readonly SkillPin[],
  name: string,
  source: SkillPinSource | undefined
): readonly SkillPin[] {
  return [...pins, { name, label: name, category: source?.category ?? null }];
}
