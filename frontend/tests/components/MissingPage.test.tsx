import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { StrictMode } from 'react';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { MissingPage } from '@/components/MissingPage';
import { useReloadHold } from '@/lib/reload-hold';

vi.mock('@sentry/react', () => ({ captureException: vi.fn() }));

const RELOAD_LOG = "[WARN] A page's chunk is missing, loading the address in full";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function Holder({ active }: { active: boolean }) {
  useReloadHold(active);
  return null;
}

// One object for every render: a new reason would start the request again.
const CHUNK_GONE = new Error('chunk gone');

function missingPage(error: unknown = CHUNK_GONE) {
  return (
    <ErrorBoundary>
      <MissingPage error={error} />
    </ErrorBoundary>
  );
}

describe('MissingPage', () => {
  let answer: ReturnType<typeof deferred<Response>>;
  let fetchMock: ReturnType<typeof vi.fn>;
  let reload: MockInstance;
  let warn: MockInstance;

  beforeEach(() => {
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

  const serverAnswers = (status: number) => act(async () => answer.resolve({ status } as Response));

  it('shows the loading placeholder until the server answers', () => {
    render(missingPage());

    expect(screen.getByRole('main')).toHaveAttribute('id', 'main-content');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('asks only for the headers of the current address, uncached and without following a redirect', () => {
    render(missingPage());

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
    render(
      <>
        <Holder active />
        {missingPage()}
      </>
    );

    await serverAnswers(200);

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('reloads when the hold is released before the server answers', async () => {
    const ui = (active: boolean) => (
      <>
        <Holder active={active} />
        {missingPage()}
      </>
    );
    const view = render(ui(true));
    view.rerender(ui(false));

    await serverAnswers(200);

    expect(reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('reloads once when React runs the effect twice', async () => {
    render(<StrictMode>{missingPage()}</StrictMode>);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await serverAnswers(200);

    expect(reload).toHaveBeenCalledTimes(1);
  });
});
