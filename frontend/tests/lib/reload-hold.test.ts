import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { finishBeforeReload, reloadReleased } from '@/lib/reload-hold';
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
