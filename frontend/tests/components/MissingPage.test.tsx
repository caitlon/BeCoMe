import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { act, render, renderHook, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { deferred, type Deferred } from '@tests/support/deferred';


const RELOAD_LOG = "[WARN] A page's chunk is missing, loading the address in full";

// One object for every render: a new reason would start the request again.
const CHUNK_GONE = new Error('chunk gone');

describe('MissingPage', () => {
  let MissingPage: typeof import('@/components/MissingPage').MissingPage;
  let finishBeforeReload: typeof import('@/lib/reload-hold').finishBeforeReload;
  let useReloadHold: typeof import('@/lib/reload-hold').useReloadHold;
  let answer: Deferred<Response>;
  let fetchMock: ReturnType<typeof vi.fn>;
  let reload: MockInstance;
  let warn: MockInstance;

  beforeEach(async () => {
    vi.useFakeTimers();
    // What holds a reload is module state.
    vi.resetModules();
    ({ MissingPage } = await import('@/components/MissingPage'));
    ({ finishBeforeReload, useReloadHold } = await import('@/lib/reload-hold'));
    answer = deferred<Response>();
    fetchMock = vi.fn(() => answer.promise);
    vi.stubGlobal('fetch', fetchMock);
    reload = vi.spyOn(globalThis.location, 'reload').mockImplementation(() => {});
    warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    // Ends what a `beforeunload` of the test began, in every module instance that listens.
    comeBack();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const missingPage = (error: unknown = CHUNK_GONE) => (
    <ErrorBoundary>
      <MissingPage error={error} />
    </ErrorBoundary>
  );

  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const leave = () => window.dispatchEvent(new Event('beforeunload'));
  // happy-dom's PageTransitionEvent drops `persisted`.
  const comeBack = () => window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
  /** Renders, and lets the second pass that comes before the server is asked. */
  const show = async (ui = missingPage()) => {
    const view = render(ui);
    await pass(1_000);
    return view;
  };
  const serverAnswers = async (status: number) => {
    answer.resolve({ status } as Response);
    await pass(50);
  };

  it('shows the loading placeholder and asks for the headers of the current address', async () => {
    render(missingPage());

    expect(screen.getByRole('main')).toHaveAttribute('id', 'main-content');
    await pass(1_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(globalThis.location.href, {
      method: 'HEAD',
      cache: 'no-store',
      redirect: 'manual',
      signal: expect.any(AbortSignal),
    });
  });

  it('asks and reloads nothing within the first second, and loads the address once after it', async () => {
    fetchMock.mockResolvedValue({ status: 200 });
    render(missingPage());

    await pass(999);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();

    await pass(5_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does nothing once it is gone from the screen within the first second', async () => {
    const view = render(missingPage());
    await pass(999);

    view.unmount();
    await pass(5_000);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  it.each([
    ['200', 200],
    ['404', 404],
    ['an opaque redirect', 0],
  ])('loads the address in full when the server answers %s', async (_name, status) => {
    await show();

    await serverAnswers(status);

    expect(reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalledWith(RELOAD_LOG, { error: 'chunk gone' });
  });

  it('logs a reason that is not an Error as a string', async () => {
    await show(missingPage(42));

    await serverAnswers(200);

    expect(warn).toHaveBeenCalledWith(RELOAD_LOG, { error: '42' });
  });

  it('shows the error screen and does not reload when the server answers 502', async () => {
    await show();

    await serverAnswers(502);

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('shows the error screen and does not reload when the server cannot be reached', async () => {
    await show();

    await act(async () => answer.reject(new TypeError('Failed to fetch')));

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('does not reload once it is gone from the screen', async () => {
    const view = await show();
    view.unmount();

    await serverAnswers(200);

    expect(reload).not.toHaveBeenCalled();
  });

  it.each(['before', 'after'])('waits for a request that starts %s the server is asked', async (when) => {
    const upload = deferred<string>();
    if (when === 'before') void finishBeforeReload(upload.promise);
    await show();
    if (when === 'after') void finishBeforeReload(upload.promise);

    await serverAnswers(200);
    await pass(9_000);
    expect(reload).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    upload.resolve('done');
    await pass(100);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the error screen instead of reloading when something holds it for ten seconds', async () => {
    const holder = renderHook(() => useReloadHold(true));
    await show();
    await serverAnswers(200);

    await pass(9_900);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await pass(100);
    expect(screen.getByRole('alert')).toBeInTheDocument();

    holder.unmount();
    await pass(1_000);
    expect(reload).not.toHaveBeenCalled();
  });

  it('does not reload over a navigation that begins while the server is asked', async () => {
    await show();
    leave();

    await serverAnswers(200);
    await pass(12_000);

    expect(reload).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await pass(14_000);
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('shows no error screen when a navigation fails the request to the server', async () => {
    await show();
    leave();

    await act(async () => answer.reject(new TypeError('Load failed')));
    await pass(12_000);

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('shows the error screen and reloads nothing when the time given to a navigation runs out', async () => {
    leave();
    render(missingPage());

    await pass(24_900);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await pass(150);

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  it('does not reload over a navigation that began during a long check', async () => {
    const holder = renderHook(() => useReloadHold(true));
    await show();
    leave();
    await pass(9_900);
    await serverAnswers(200);
    await pass(9_800);

    holder.unmount();
    await pass(200);

    expect(reload).not.toHaveBeenCalled();
  });

  it('does not take an earlier return from the cache for the end of a later navigation', async () => {
    leave();
    comeBack();
    leave();
    fetchMock.mockResolvedValue({ status: 200 });
    render(missingPage());

    await pass(25_200);

    expect(reload).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('reloads as usual for a chunk that fails later, when nobody is leaving', async () => {
    leave();
    await pass(25_000);
    await show();

    await serverAnswers(200);

    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('reloads a page that comes back from the back/forward cache', async () => {
    await show();
    leave();
    await act(async () => answer.reject(new TypeError('Load failed')));
    fetchMock.mockResolvedValue({ status: 200 });
    await pass(5_000);
    expect(reload).not.toHaveBeenCalled();

    comeBack();
    await pass(200);

    expect(reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('reloads once when React runs the effect twice', async () => {
    await show(<StrictMode>{missingPage()}</StrictMode>);
    // The first run of the effect is over before it has asked anything.
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await serverAnswers(200);

    expect(reload).toHaveBeenCalledTimes(1);
  });
});
