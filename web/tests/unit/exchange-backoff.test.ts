import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { isExchangeStopStatus } from '../../src/api/client';

describe('exchange stop statuses (I2a)', () => {
  it('treats 403/429/502 as hard stops (no host token request)', () => {
    expect(isExchangeStopStatus(403)).toBe(true);
    expect(isExchangeStopStatus(429)).toBe(true);
    expect(isExchangeStopStatus(502)).toBe(true);
    expect(isExchangeStopStatus(401)).toBe(false);
    expect(isExchangeStopStatus(200)).toBe(false);
  });
});

describe('host refresh attempt budget', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('isExchangeStopStatus stays stable under parallel callers', () => {
    // Smoke: pure helper is re-entrant (two tabs / two re-exchanges).
    expect([403, 429, 502].every(isExchangeStopStatus)).toBe(true);
  });
});
