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

  it('lasts twenty-five seconds from the last sign of it, and leaves the document standing', async () => {
    const ended = vi.fn();
    leave();
    await vi.advanceTimersByTimeAsync(10_000);
    leave();
    void leavingEnded().then(ended);

    await vi.advanceTimersByTimeAsync(24_999);
    expect(isLeaving()).toBe(true);
    expect(ended).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(51);
    expect(isLeaving()).toBe(false);
    expect(ended).toHaveBeenCalledWith(false);
  });

  it('ends with the word that the document came back, when the cache brought it back', async () => {
    const ended = vi.fn();
    leave();
    void leavingEnded().then(ended);

    show(true);
    await vi.advanceTimersByTimeAsync(50);

    expect(ended).toHaveBeenCalledWith(true);
  });

  it('is over for a document that comes back from the back/forward cache, and for no other', () => {
    leave();

    show(false);
    expect(isLeaving()).toBe(true);

    show(true);
    expect(isLeaving()).toBe(false);
  });
});

describe('the Navigation API as a sign of leaving', () => {
  const show = () => window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
  // Added by each instance of the module, so each test listens with a fresh one.
  async function withNavigation(navigation: EventTarget | undefined) {
    vi.stubGlobal('navigation', navigation);
    vi.resetModules();
    return import('@/lib/reload-hold');
  }
  const navigate = (navigation: EventTarget, sameDocument: boolean, downloadRequest: string | null = null) =>
    navigation.dispatchEvent(
      Object.assign(new Event('navigate'), { destination: { sameDocument }, downloadRequest }),
    );

  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => {
    show();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('counts a navigation to another document', async () => {
    const navigation = new EventTarget();
    const { isLeaving } = await withNavigation(navigation);

    navigate(navigation, false);

    expect(isLeaving()).toBe(true);
  });

  it.each([
    ['a step within the document, as the router takes', true, null],
    ['a download', false, 'result.pdf'],
    ['a download with no file name', false, ''],
  ])('does not count %s', async (_name, sameDocument, downloadRequest) => {
    const navigation = new EventTarget();
    const { isLeaving } = await withNavigation(navigation);

    navigate(navigation, sameDocument, downloadRequest);

    expect(isLeaving()).toBe(false);
  });

  it('runs one time with `beforeunload`, from the later of the two', async () => {
    const navigation = new EventTarget();
    const { isLeaving } = await withNavigation(navigation);

    navigate(navigation, false);
    await vi.advanceTimersByTimeAsync(10_000);
    window.dispatchEvent(new Event('beforeunload'));

    await vi.advanceTimersByTimeAsync(24_999);
    expect(isLeaving()).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(isLeaving()).toBe(false);
  });

  it('is not needed: without it `beforeunload` counts as before', async () => {
    const { isLeaving } = await withNavigation(undefined);

    window.dispatchEvent(new Event('beforeunload'));

    expect(isLeaving()).toBe(true);
  });
});
