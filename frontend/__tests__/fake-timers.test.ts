import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

describe('Fake timers test', () => {
  beforeEach(() => {
    vi.useFakeTimers({ 
      now: new Date(0),
      toFake: ['Date', 'setTimeout', 'setInterval'] 
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('should advance Date.now', () => {
    expect(Date.now()).toBe(0);
    vi.advanceTimersByTime(30000);
    expect(Date.now()).toBe(30000);
  });

  it('should work with arrow function', () => {
    vi.advanceTimersByTime(30000);
    const getTime = () => Date.now();
    expect(getTime()).toBe(30000);
  });
});
