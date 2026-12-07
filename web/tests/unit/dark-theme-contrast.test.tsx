import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { PluginLogo } from '../../src/components/ui/PluginLogo';

const styles = readFileSync(resolve(process.cwd(), 'src/styles.css'), 'utf8');

type Rule = { selector: string; body: string };

/** Плоские правила CSS (вложенные @media раскрываются: берём внутренние блоки). */
function rules(css: string): Rule[] {
  const found: Rule[] = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  const source = css.replace(/\/\*[\s\S]*?\*\//g, '');
  let match: RegExpExecArray | null;
  while ((match = re.exec(source)) !== null) {
    const selector = match[1].trim();
    const body = match[2];
    if (selector && body.trim()) found.push({ selector, body });
  }
  return found;
}

const selectorHas = (selector: string, target: string): boolean =>
  selector
    .split(',')
    .map(part => part.trim())
    .includes(target);

const declaration = (body: string, property: string): string | null => {
  const re = new RegExp(`(?:^|[;{\\s])${property}\\s*:\\s*([^;}]+)`, 'i');
  const hit = re.exec(body);
  return hit ? hit[1].trim() : null;
};

/** Опакованный светлый фон, который не переключается темой. */
const FIXED_LIGHT_BG = /^(var\(--kimi-(pure-)?white\)|#fff(?:fff)?|white)$/i;
/** Текст, который в тёмной теме становится светлым. */
const THEME_RELATIVE_TEXT =
  /^(var\(--text(?:-muted)?\)|var\(--kimi-neutral\)|var\(--kimi-labels-|var\(--bg-)/i;
/** Инвертированный фон (в тёмной теме = светлый). */
const NEUTRAL_INK_BG = /color-mix\(in srgb, var\(--kimi-neutral\) (?:8[0-9]|9[0-9]|100)%/i;
/** Фиксированный светлый текст. */
const FIXED_LIGHT_TEXT = /^var\(--kimi-(pure-)?white\)$/i;

/**
 * Регрессия «при включении тёмной темы половина текста не видна»: правило не
 * должно скрещивать непереключаемый светлый фон с токеном текста, который в
 * тёмной теме тоже светлый — получается белое на белом.
 */
function fixedLightOnThemeText(css: string): string[] {
  return rules(css)
    .filter(rule => {
      const background =
        declaration(rule.body, 'background') ?? declaration(rule.body, 'background-color');
      const color = declaration(rule.body, 'color');
      if (!background || !color) return false;
      if (!FIXED_LIGHT_BG.test(background)) return false;
      // QR-код обязан оставаться чёрным на белой подложке в обеих темах.
      if (selectorHas(rule.selector, '.get-app__qr')) return false;
      return THEME_RELATIVE_TEXT.test(color);
    })
    .map(rule => rule.selector);
}

/** Обратная ошибка: инвертированный (в тёмной теме белый) фон + фиксированный белый текст. */
function whiteOnInvertedSurface(css: string): string[] {
  return rules(css)
    .filter(rule => {
      const background =
        declaration(rule.body, 'background') ?? declaration(rule.body, 'background-color');
      const color = declaration(rule.body, 'color');
      if (!background || !color) return false;
      if (!NEUTRAL_INK_BG.test(background)) return false;
      return FIXED_LIGHT_TEXT.test(color);
    })
    .map(rule => rule.selector);
}

describe('dark theme contrast pairs', () => {
  it('parses the stylesheet it guards', () => {
    expect(rules(styles).length).toBeGreaterThan(100);
    const newChat = rules(styles).find(rule => selectorHas(rule.selector, '.history-sidebar__new'));
    expect(newChat).toBeDefined();
    expect(declaration(newChat?.body ?? '', 'background')).toMatch(/var\(--kimi-bg-primary\)/);
  });

  it('catches the regression it exists for', () => {
    expect(
      fixedLightOnThemeText(
        '.old{background:var(--kimi-pure-white);color:var(--kimi-labels-primary)}'
      )
    ).toEqual(['.old']);
    expect(
      whiteOnInvertedSurface(
        '.old{background:color-mix(in srgb, var(--kimi-neutral) 90%, transparent);color:var(--kimi-pure-white)}'
      )
    ).toEqual(['.old']);
  });

  it('never pairs a fixed light surface with theme-relative text', () => {
    expect(fixedLightOnThemeText(styles)).toEqual([]);
  });

  it('never paints fixed white text on an inverted surface', () => {
    expect(whiteOnInvertedSurface(styles)).toEqual([]);
  });

  it('picks the readable initial for a mid-tone brand tile', () => {
    const bright = render(<PluginLogo id="unknown-cyan" name="Cyan" accent="#00c4cc" />);
    expect(bright.container.querySelector('.plugin-logo__letter')).toHaveStyle({
      color: 'var(--kimi-ink)',
    });

    const deep = render(<PluginLogo id="unknown-navy" name="Navy" accent="#1a3c6e" />);
    expect(deep.container.querySelector('.plugin-logo__letter')).toHaveStyle({
      color: 'var(--kimi-white)',
    });
  });
});
