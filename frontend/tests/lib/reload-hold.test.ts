import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { finishBeforeReload, isLeaving, leavingEnded, reloadReleased } from '@/lib/reload-hold';
import { deferred } from '@tests/support/deferred';

describe('reloadReleased', () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it('does not take the gap between two holds for the end of them', async () => {
    const [request, message] = [deferred<void>(), deferred<void>()];
    void finishBeforeReload(request.promise);
    const released = vi.fn();
    void reloadReleased(10_000).then(released);

    await vi.advanceTimersByTimeAsync(149);
    request.resolve();
    await vi.advanceTimersByTimeAsync(1);
    void finishBeforeReload(message.promise);
    await vi.advanceTimersByTimeAsync(500);
    expect(released).not.toHaveBeenCalled();

    message.resolve();
    await vi.advanceTimersByTimeAsync(100);
    expect(released).toHaveBeenCalledWith(true);
  });

  it('does not give up on a hold that ends right at the limit', async () => {
    const request = deferred<void>();
    void finishBeforeReload(request.promise);
    const released = vi.fn();
    void reloadReleased(1_000).then(released);

    await vi.advanceTimersByTimeAsync(999);
    request.resolve();
    await vi.advanceTimersByTimeAsync(51);

    expect(released).toHaveBeenCalledWith(true);
  });
});

describe('leaving the document', () => {
  const leave = () => window.dispatchEvent(new Event('beforeunload'));
  // happy-dom's PageTransitionEvent drops `persisted`.
  const show = (persisted: boolean) => window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted }));

  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => {
    show(true);
    vi.useRealTimers();
  });

  it('lasts fifteen seconds from the last sign of it', async () => {
    const ended = vi.fn();
    leave();
    await vi.advanceTimersByTimeAsync(10_000);
    leave();
    void leavingEnded().then(ended);

    await vi.advanceTimersByTimeAsync(14_999);
    expect(isLeaving()).toBe(true);
    expect(ended).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(51);
    expect(isLeaving()).toBe(false);
    expect(ended).toHaveBeenCalled();
  });

  it('is over for a document that comes back from the back/forward cache, and for no other', () => {
    leave();

    show(false);
    expect(isLeaving()).toBe(true);

    show(true);
    expect(isLeaving()).toBe(false);
  });
});
