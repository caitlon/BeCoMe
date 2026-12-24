import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LOCK_WAIT_MS, withRefreshLock } from '@/lib/refresh-lock';
import { deferred } from '@tests/support/deferred';
import { FakeLockManager } from '@tests/support/fake-lock-manager';

function stubLocks(locks: unknown): void {
  vi.stubGlobal('navigator', { locks });
}

describe('withRefreshLock', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    stubLocks(new FakeLockManager());
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('runs the work at once, as one that did not wait, when the lock is free', async () => {
    const work = vi.fn().mockResolvedValue(undefined);

    await withRefreshLock(work);

    expect(work.mock.calls).toEqual([[false]]);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('lets a second caller in only after the first one is through, and tells it so', async () => {
    const first = deferred<void>();
    const second = vi.fn().mockResolvedValue(undefined);

    const holder = withRefreshLock(() => first.promise);
    const waiter = withRefreshLock(second);
    await vi.advanceTimersByTimeAsync(LOCK_WAIT_MS - 1);
    expect(second).not.toHaveBeenCalled();

    first.resolve();
    await Promise.all([holder, waiter]);
    expect(second.mock.calls).toEqual([[true]]);
  });

  it('stops waiting for a tab that never lets go', async () => {
    const stuck = deferred<void>();
    const second = vi.fn().mockResolvedValue(undefined);

    void withRefreshLock(() => stuck.promise);
    const waiter = withRefreshLock(second);
    await vi.advanceTimersByTimeAsync(LOCK_WAIT_MS);
    await waiter;

    expect(second.mock.calls).toEqual([[true]]);
  });

  it('lets the tabs that stopped waiting go on one after the other', async () => {
    const stuck = deferred<void>();
    const [first, second] = [deferred<void>(), deferred<void>()];
    const works = [vi.fn(() => first.promise), vi.fn(() => second.promise)];

    void withRefreshLock(() => stuck.promise);
    const waiters = works.map((work) => withRefreshLock(work));
    await vi.advanceTimersByTimeAsync(LOCK_WAIT_MS);
    expect(works.map((work) => work.mock.calls)).toEqual([[[true]], []]);

    first.resolve();
    second.resolve();
    await Promise.all(waiters);
    expect(works.map((work) => work.mock.calls)).toEqual([[[true]], [[true]]]);
  });

  it('waits twice at most', async () => {
    const stuck = deferred<void>();
    const last = vi.fn().mockResolvedValue(undefined);

    for (let tab = 0; tab < 2; tab += 1) void withRefreshLock(() => stuck.promise);
    const waiter = withRefreshLock(last);
    await vi.advanceTimersByTimeAsync(2 * LOCK_WAIT_MS - 1);
    expect(last).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await waiter;

    expect(last.mock.calls).toEqual([[true]]);
  });

  it('does not cut the work short once the wait has ended', async () => {
    const [other, slow] = [deferred<void>(), deferred<void>()];
    const work = vi.fn(() => slow.promise);
    let settled = false;

    void withRefreshLock(() => other.promise);
    const waiter = withRefreshLock(work).finally(() => {
      settled = true;
    });
    other.resolve();
    await vi.advanceTimersByTimeAsync(3 * LOCK_WAIT_MS);
    expect(settled).toBe(false);

    slow.resolve();
    await expect(waiter).resolves.toBeUndefined();
    expect(work.mock.calls).toEqual([[true]]);
  });

  it.each([
    ['at once', false],
    ['after a wait', true],
  ])('passes a failure of the work on and runs it once, %s', async (_name, waits) => {
    const other = deferred<void>();
    if (waits) void withRefreshLock(() => other.promise);
    const work = vi.fn().mockRejectedValue(new Error('refused'));

    const result = withRefreshLock(work);
    other.resolve();

    await expect(result).rejects.toThrow('refused');
    expect(work.mock.calls).toEqual([[waits]]);
    const next = vi.fn().mockResolvedValue(undefined);
    await withRefreshLock(next);
    expect(next.mock.calls).toEqual([[false]]);
  });

  it('runs the work without a lock in a browser that has none', async () => {
    stubLocks(undefined);
    const work = vi.fn().mockResolvedValue(undefined);

    await withRefreshLock(work);

    expect(work.mock.calls).toEqual([[false]]);
  });

  it('runs the work when the browser refuses the lock', async () => {
    stubLocks({ request: vi.fn().mockRejectedValue(new DOMException('denied', 'SecurityError')) });
    const work = vi.fn().mockResolvedValue(undefined);

    await withRefreshLock(work);

    expect(work).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });
});
