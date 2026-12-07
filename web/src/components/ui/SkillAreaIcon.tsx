import type { CSSProperties, ReactNode } from 'react';

export type SkillAreaIconProps = {
  /** Declared area id from the catalog; unknown ids fall back to a neutral mark. */
  area: string;
  size?: number;
};

/**
 * Area glyph for a skill card.
 *
 * The mark describes the *area* the skill declares, not the skill name: the catalog is
 * open-ended (any `SKILL.md` in the product root appears here), so a per-name icon table
 * would silently rot into a page of identical fallback sparks.
 *
 * Every glyph is stroke-only on purpose. Translucent fills (the first iteration used
 * `opacity="0.14"` shapes) turn into grey smudges at 22–24px and read as a broken icon
 * on a 1× display, so the shape — not a wash — has to carry the mark.
 */
const STROKE = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.7,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const;

const AREA_MARKS: Record<string, ReactNode> = {
  documents: (
    <>
      <rect x="5.4" y="3.9" width="13.2" height="16.2" rx="2.4" {...STROKE} />
      <path d="M8.8 8.5h6.4M8.8 12h6.4M8.8 15.5h3.8" {...STROKE} />
    </>
  ),
  analysis: (
    <path
      d="M5.2 18.7v-4.4M9.7 18.7v-7.7M14.3 18.7v-5.5M18.8 18.7V6.3"
      {...STROKE}
      strokeWidth={1.9}
    />
  ),
  planning: (
    <>
      <rect x="4.8" y="4.6" width="14.4" height="14.8" rx="2.6" {...STROKE} />
      <path d="M8.6 9.9l1.7 1.7 3.2-3.4" {...STROKE} />
      <path d="M8.6 15.4h6.8" {...STROKE} />
    </>
  ),
  engineering: (
    <>
      <path d="M9.1 8.2L5.3 12l3.8 3.8M14.9 8.2l3.8 3.8-3.8 3.8" {...STROKE} />
      <path d="M13.2 6.4l-2.4 11.2" {...STROKE} />
    </>
  ),
  marketing: (
    <>
      <path
        d="M4.6 10.2v3.6a1.5 1.5 0 0 0 1.5 1.5h1.6l6.2 3.5V5.2L7.7 8.7H6.1a1.5 1.5 0 0 0-1.5 1.5Z"
        {...STROKE}
      />
      <path d="M17.7 9.3a4.3 4.3 0 0 1 0 5.4" {...STROKE} />
    </>
  ),
  localization: (
    <>
      <circle cx="12" cy="12" r="7.3" {...STROKE} />
      <path d="M4.7 12h14.6" {...STROKE} />
      <path
        d="M12 4.7c2.1 2 3.2 4.4 3.2 7.3s-1.1 5.3-3.2 7.3c-2.1-2-3.2-4.4-3.2-7.3S9.9 6.7 12 4.7Z"
        {...STROKE}
        strokeWidth={1.5}
      />
    </>
  ),
  other: (
    <path
      d="M12 4.6l1.45 4.2 4.35.1-3.5 2.7 1.35 4.2L12 13.4l-3.65 2.4 1.35-4.2-3.5-2.7 4.35-.1z"
      fill="currentColor"
    />
  ),
};

export function SkillAreaIcon({ area, size = 22 }: SkillAreaIconProps) {
  const box: CSSProperties = { width: size, height: size, display: 'block', flexShrink: 0 };
  return (
    <svg viewBox="0 0 24 24" style={box} shapeRendering="geometricPrecision" aria-hidden>
      {AREA_MARKS[area] ?? AREA_MARKS.other}
    </svg>
  );
}
