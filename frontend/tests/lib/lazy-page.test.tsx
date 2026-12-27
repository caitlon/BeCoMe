import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { Suspense, type ComponentType, type ReactNode } from 'react';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { deferred } from '@tests/support/deferred';

// Hoisted so the same spy reaches the modules re-imported after vi.resetModules().
const reporting = vi.hoisted(() => ({ reportError: vi.fn(), startErrorReporting: vi.fn() }));
vi.mock('@/lib/error-reporting', () => reporting);

type PageModule = { default: ComponentType };

function inApp(page: ReactNode) {
  return (
    <ErrorBoundary>
      <Suspense fallback={<p>loading</p>}>{page}</Suspense>
    </ErrorBoundary>
  );
}

describe('lazyPage', () => {
  let lazyPage: typeof import('@/lib/lazy-page').lazyPage;
  let fetchMock: ReturnType<typeof vi.fn>;
  let reload: MockInstance;

  beforeEach(async () => {
    // Whether any page has loaded is module state.
    vi.resetModules();
    ({ lazyPage } = await import('@/lib/lazy-page'));
    reporting.reportError.mockClear();
    fetchMock = vi.fn().mockResolvedValue({ status: 200 });
    vi.stubGlobal('fetch', fetchMock);
    reload = vi.spyOn(globalThis.location, 'reload').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.spyOn(console, 'warn').mockImplementation(() => {});
  });

  afterEach(() => {
    // Ends what a `beforeunload` of the test began, in every module instance that listens.
    window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  /** A page whose chunk arrives or fails when the test says so. */
  function pageToLoad() {
    const chunk = deferred<PageModule>();
    const load = vi.fn(() => chunk.promise);
    return { Page: lazyPage(load), load, chunk };
  }

  async function loadAPage() {
    const { Page, chunk } = pageToLoad();
    const view = render(inApp(<Page />));
    await act(async () => chunk.resolve({ default: () => <p>first page</p> }));
    expect(screen.getByText('first page')).toBeInTheDocument();
    view.unmount();
  }

  it('renders a page that loads, and asks the server for nothing', async () => {
    const { Page, chunk } = pageToLoad();
    render(inApp(<Page />));

    await act(async () => chunk.resolve({ default: () => <p>the page</p> }));

    expect(screen.getByText('the page')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  it('leaves the error screen, and no reload, when the first page of the document fails', async () => {
    const { Page, chunk } = pageToLoad();
    render(inApp(<Page />));
    const error = new Error('chunk gone');

    await act(async () => chunk.reject(error));

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
    expect(reporting.reportError).toHaveBeenCalledTimes(1);
    expect(reporting.reportError).toHaveBeenCalledWith(error, expect.anything());
  });

  it('shows the placeholder, and reloads and reports nothing, when leaving aborts the first page', async () => {
    vi.useFakeTimers();
    const { Page, chunk } = pageToLoad();
    render(inApp(<Page />));

    window.dispatchEvent(new Event('beforeunload'));
    await act(async () => chunk.reject(new Error('import aborted')));
    await act(() => vi.advanceTimersByTimeAsync(9_000));

    expect(screen.getByRole('main')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
    expect(reporting.reportError).not.toHaveBeenCalled();
  });

  it('loads the address in full when a page fails after another one loaded', async () => {
    await loadAPage();
    vi.useFakeTimers();
    const { Page, chunk } = pageToLoad();
    render(inApp(<Page />));

    await act(async () => chunk.reject(new Error('chunk gone')));
    await act(() => vi.advanceTimersByTimeAsync(1_100));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(globalThis.location.href, expect.objectContaining({ method: 'HEAD' }));
    expect(reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(reporting.reportError).not.toHaveBeenCalled();
  });

  it('does not reload for a page the person left before it failed, until that page is shown', async () => {
    await loadAPage();
    const { Page, load, chunk } = pageToLoad();
    const view = render(inApp(<Page />));
    expect(load).toHaveBeenCalledTimes(1);
    view.rerender(inApp(<p>elsewhere</p>));

    await act(async () => chunk.reject(new Error('chunk gone')));

    expect(screen.getByText('elsewhere')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();

    vi.useFakeTimers();
    await act(async () => view.rerender(inApp(<Page />)));
    await act(() => vi.advanceTimersByTimeAsync(1_100));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('renders at once when it was loaded ahead', async () => {
    const { Page, load, chunk } = pageToLoad();
    chunk.resolve({ default: () => <p>the page</p> });
    await Page.preload();

    render(inApp(<Page />));

    expect(screen.getByText('the page')).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('leaves a failure to load ahead to the render', async () => {
    const load = vi.fn<() => Promise<PageModule>>().mockRejectedValueOnce(new Error('chunk gone'));
    load.mockResolvedValueOnce({ default: () => <p>the page</p> });
    const Page = lazyPage(load);
    await Page.preload();

    render(inApp(<Page />));

    expect(await screen.findByText('the page')).toBeInTheDocument();
  });

  it('keeps the page mounted when its chunk is loaded again', async () => {
    const { Page, chunk } = pageToLoad();
    const view = render(inApp(<Page />));
    await act(async () => chunk.resolve({ default: () => <input aria-label="draft" /> }));
    const input = screen.getByLabelText('draft');

    await Page.preload();
    view.rerender(inApp(<Page />));

    expect(screen.getByLabelText('draft')).toBe(input);
  });
});
