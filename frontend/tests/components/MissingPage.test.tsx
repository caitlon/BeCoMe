import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { deferred, type Deferred } from '@tests/support/deferred';

vi.mock('@sentry/react', () => ({ captureException: vi.fn() }));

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
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const missingPage = (error: unknown = CHUNK_GONE) => (
    <ErrorBoundary>
      <MissingPage error={error} />
    </ErrorBoundary>
  );

  const serverAnswers = (status: number) => act(async () => answer.resolve({ status } as Response));

  it('shows the loading placeholder and asks for the headers of the current address', () => {
    render(missingPage());

    expect(screen.getByRole('main')).toHaveAttribute('id', 'main-content');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(globalThis.location.href, {
      method: 'HEAD',
      cache: 'no-store',
      redirect: 'manual',
      signal: expect.any(AbortSignal),
    });
  });

  it.each([
    ['200', 200],
    ['404', 404],
    ['an opaque redirect', 0],
  ])('loads the address in full when the server answers %s', async (_name, status) => {
    render(missingPage());

    await serverAnswers(status);

    expect(reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalledWith(RELOAD_LOG, { error: 'chunk gone' });
  });

  it('logs a reason that is not an Error as a string', async () => {
    render(missingPage(42));

    await serverAnswers(200);

    expect(warn).toHaveBeenCalledWith(RELOAD_LOG, { error: '42' });
  });

  it('shows the error screen and does not reload when the server answers 502', async () => {
    render(missingPage());

    await serverAnswers(502);

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('shows the error screen and does not reload when the server cannot be reached', async () => {
    render(missingPage());

    await act(async () => answer.reject(new TypeError('Failed to fetch')));

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('does not reload once it is gone from the screen', async () => {
    const view = render(missingPage());
    view.unmount();

    await serverAnswers(200);

    expect(reload).not.toHaveBeenCalled();
  });

  it('shows the error screen instead of reloading while something holds the reload', async () => {
    renderHook(() => useReloadHold(true));
    render(missingPage());

    await serverAnswers(200);

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it.each(['before', 'after'])('waits for a request that starts %s the server is asked', async (when) => {
    const upload = deferred<string>();
    if (when === 'before') void finishBeforeReload(upload.promise);
    render(missingPage());
    if (when === 'after') void finishBeforeReload(upload.promise);

    await serverAnswers(200);
    expect(reload).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    upload.resolve('done');
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  describe('after a request that failed', () => {
    beforeEach(() => void vi.useFakeTimers());
    afterEach(() => void vi.useRealTimers());

    it.each([
      ['keeps the page while its message is on screen', 4_999, 0],
      ['reloads once the message is gone', 5_000, 1],
    ])('%s', async (_name, elapsed, reloads) => {
      await finishBeforeReload(Promise.reject(new Error('refused'))).catch(() => {});
      await vi.advanceTimersByTimeAsync(elapsed);

      render(missingPage());
      await serverAnswers(200);

      expect(reload).toHaveBeenCalledTimes(reloads);
      expect(screen.queryAllByRole('alert')).toHaveLength(1 - reloads);
    });

    it('keeps the page when the request fails while the page waits', async () => {
      const save = deferred<string>();
      finishBeforeReload(save.promise).catch(() => {});
      render(missingPage());
      await serverAnswers(200);

      save.reject(new Error('refused'));
      await act(() => vi.advanceTimersByTimeAsync(1));

      expect(screen.getByRole('alert')).toBeInTheDocument();
      expect(reload).not.toHaveBeenCalled();
    });
  });

  it('shows the error screen, and cancels nothing, when a request takes longer than ten seconds', async () => {
    vi.useFakeTimers();
    const upload = deferred<string>();
    try {
      void finishBeforeReload(upload.promise);
      render(missingPage());
      await serverAnswers(200);

      await act(() => vi.advanceTimersByTimeAsync(9_999));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(1));

      expect(screen.getByRole('alert')).toBeInTheDocument();
      expect(reload).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
      upload.resolve('done');
      await upload.promise;
    }
  });

  it('reloads once when React runs the effect twice', async () => {
    render(<StrictMode>{missingPage()}</StrictMode>);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await serverAnswers(200);

    expect(reload).toHaveBeenCalledTimes(1);
  });
});
