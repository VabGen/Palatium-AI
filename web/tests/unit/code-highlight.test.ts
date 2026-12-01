import { describe, expect, it } from 'vitest';

import {
  CODE_COLLAPSE_AFTER,
  codeLineCount,
  hiddenCodeLineCount,
  highlightCode,
  resolveCodeLanguage,
  visibleCodeContent,
} from '../../src/lib/codeHighlight';

describe('codeHighlight', () => {
  it('normalizes fence aliases to sugar-high canonical names', () => {
    expect(resolveCodeLanguage('py')).toBe('python');
    expect(resolveCodeLanguage('ts')).toBe('typescript');
    expect(resolveCodeLanguage('bash')).toBe('shell');
    expect(resolveCodeLanguage('text')).toBe('plaintext');
    expect(resolveCodeLanguage('nope')).toBe('plaintext');
  });

  it('escapes markup so highlight HTML is safe to inject', () => {
    const html = highlightCode('<script>alert(1)</script>', 'html');
    expect(html).not.toContain('<script>');
    expect(html).toContain('&lt;');
    expect(html).toContain('sh__line');
  });

  it('highlights python keywords for agent fences', () => {
    const html = highlightCode('def greet():\n    return 1\n', 'python');
    expect(html).toContain('sh__token--keyword');
    expect(html).toContain('def');
  });

  it('collapses display to the first CODE_COLLAPSE_AFTER lines', () => {
    const lines = Array.from({ length: CODE_COLLAPSE_AFTER + 5 }, (_, i) => `line-${i}`);
    const source = lines.join('\n');
    expect(codeLineCount(source)).toBe(CODE_COLLAPSE_AFTER + 5);
    expect(hiddenCodeLineCount(source)).toBe(5);
    expect(visibleCodeContent(source, false).split('\n')).toHaveLength(CODE_COLLAPSE_AFTER);
    expect(visibleCodeContent(source, true)).toBe(source);
    expect(hiddenCodeLineCount('short\nonly')).toBe(0);
  });
});
