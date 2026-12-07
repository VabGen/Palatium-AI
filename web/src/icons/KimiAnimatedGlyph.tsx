import { useEffect, useId, useMemo, useRef } from 'react';
import { KIMI_ANIMATED_SVGS, type KimiAnimatedName } from './kimiAnimatedSvgs';

export type { KimiAnimatedName };

type Props = {
  name: KimiAnimatedName;
  size?: number;
  className?: string;
  /**
   * kimi `.is-collapse`: the sidebar is folded, so `toggle` must offer «развернуть»
   * — its chevron points right instead of left. Ignored by other glyphs.
   */
  collapsed?: boolean;
};

/** Scope every SVG id so rail + chip instances of the same glyph do not clash. */
function scopeSvg(html: string, scope: string): string {
  const ids = new Set<string>();
  for (const match of html.matchAll(/\bid="([^"]+)"/g)) {
    ids.add(match[1]!);
  }
  const ordered = [...ids].sort((a, b) => b.length - a.length);
  let out = html;
  for (const id of ordered) {
    const scoped = `${id}-${scope}`;
    out = out.split(id).join(scoped);
  }
  return out;
}

function setLayers(root: HTMLElement, phase: 'idle' | 'enter'): void {
  const svg = root.querySelector('svg');
  if (!svg) return;
  svg.querySelectorAll('[data-animation-icon-layer="idle"]').forEach(el => {
    el.toggleAttribute('hidden', phase === 'enter');
  });
  svg.querySelectorAll('[data-animation-icon-layer="enter"]').forEach(el => {
    el.toggleAttribute('hidden', phase !== 'enter');
    if (phase !== 'enter') return;
    el.querySelectorAll('animate, animateTransform, animateMotion').forEach(node => {
      const anim = node as SVGAnimationElement;
      try {
        anim.beginElement();
      } catch {
        /* Some engines throw when the timeline is not ready yet. */
      }
    });
  });
}

/**
 * kimi.com rail / publisher icons — full enter timelines from
 * `[data-animation-icon]` SVGs (CSS keyframes + SMIL layers).
 *
 * Hover host = closest `button` / `a` / `[data-kimi-anim-host]` (kimi puts
 * `data-animation-icon-wrapper` on the row content).
 */
export function KimiAnimatedGlyph({ name, size = 18, className, collapsed = false }: Props) {
  const reactId = useId().replace(/:/g, '');
  const wrapRef = useRef<HTMLSpanElement>(null);
  const html = useMemo(() => scopeSvg(KIMI_ANIMATED_SVGS[name], reactId), [name, reactId]);

  /* The direction switch is a class on the SVG itself (kimi ships `is-collapse`
     keyframes inside the extracted markup); re-apply after each re-render. */
  useEffect(() => {
    wrapRef.current?.querySelector('svg')?.classList.toggle('is-collapse', collapsed);
  }, [html, collapsed]);

  useEffect(() => {
    const node = wrapRef.current;
    if (!node) return;

    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
    const host =
      node.closest<HTMLElement>('button, a, [data-kimi-anim-host], .product-chip') ?? node;

    const apply = (phase: 'idle' | 'enter') => {
      const next = reduce.matches ? 'idle' : phase;
      node.setAttribute('data-animation-phase', next);
      setLayers(node, next);
    };

    const onEnter = () => apply('enter');
    const onLeave = () => apply('idle');

    apply('idle');
    host.addEventListener('pointerenter', onEnter);
    host.addEventListener('pointerleave', onLeave);
    reduce.addEventListener('change', onLeave);

    return () => {
      host.removeEventListener('pointerenter', onEnter);
      host.removeEventListener('pointerleave', onLeave);
      reduce.removeEventListener('change', onLeave);
    };
  }, [html]);

  return (
    <span
      ref={wrapRef}
      className={className}
      data-animation-icon-wrapper=""
      data-animation-phase="idle"
      style={{
        display: 'inline-flex',
        width: size,
        height: size,
        flexShrink: 0,
        alignItems: 'center',
        justifyContent: 'center',
        lineHeight: 0,
      }}
      // eslint-disable-next-line @eslint-react/dom-no-dangerously-set-innerhtml -- static kimi.com extracts; never user input
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

export function isKimiAnimatedName(name: string): name is KimiAnimatedName {
  return Object.prototype.hasOwnProperty.call(KIMI_ANIMATED_SVGS, name);
}
