import { lazy, Suspense } from 'react';
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { act, render, screen, waitFor } from '@tests/utils';
import { ProtectedRoute } from '@/components/auth/ProtectedRoute';
import { ServiceUnavailable } from '@/components/auth/ServiceUnavailable';
import { PageLoader } from '@/components/PageLoader';
import { AuthProvider } from '@/contexts/AuthContext';
import { api } from '@/lib/api';
import { NetworkError, ServerError, UnauthorizedError } from '@/lib/errors';
import { User } from '@/types/api';
import { createUser } from '@tests/factories/user';
import { deferred } from '@tests/support/deferred';

vi.mock('@/lib/api', () => ({
  api: {
    getCurrentUser: vi.fn(),
    setOnSessionExpired: vi.fn(),
    sessionChanged: vi.fn(),
  },
}));

const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';
const OFFLINE = 'You seem to be offline. Check your connection and try again.';
const STILL_OFFLINE = 'There is still no connection. Check it and try again.';
const STILL_UNAVAILABLE = 'The service is still unavailable. Please try again in a moment.';

function Page({ title = 'The page' }: { readonly title?: string }) {
  return (
    <main id="main-content" tabIndex={-1}>
      <h1>{title}</h1>
    </main>
  );
}

const mainOf = (title: string) => screen.getByRole('heading', { name: title }).parentElement;

// The panel behind the real session, with the focus on its button.
async function openPanel(children: React.ReactNode = <Page />, failure: Error = new ServerError()) {
  vi.mocked(api.getCurrentUser).mockRejectedValueOnce(failure);
  render(
    <AuthProvider>
      <Suspense fallback={<PageLoader />}>
        <ProtectedRoute>{children}</ProtectedRoute>
      </Suspense>
    </AuthProvider>
  );
  const button = await screen.findByRole('button', { name: 'Try again' });
  act(() => button.focus());
  return button;
}

// The next session check, which the test answers itself.
function holdNextCheck() {
  const answer = deferred<User>();
  vi.mocked(api.getCurrentUser).mockReturnValueOnce(answer.promise);
  return answer;
}

describe('ServiceUnavailable', () => {
  beforeEach(() => {
    vi.mocked(api.getCurrentUser).mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders a focusable main#main-content so the skip link has a target', () => {
    render(<ServiceUnavailable failedChecks={3} offline={false} onRetry={vi.fn()} />);

    const main = screen.getByRole('main');
    expect(main).toHaveAttribute('id', 'main-content');
    expect(main).toHaveAttribute('tabindex', '-1');
  });

  // Whatever changes inside an alert has the whole of it read again.
  it('alerts with the message alone, so that the label of the button is not read with it', () => {
    render(<ServiceUnavailable failedChecks={3} offline={false} onRetry={vi.fn()} />);

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(UNAVAILABLE);
    expect(alert).not.toContainElement(screen.getByRole('button', { name: 'Try again' }));
    expect(screen.getByRole('main')).toContainElement(alert);
  });

  it('names the connection at which a check failed, until the next check fails', async () => {
    const user = userEvent.setup();
    const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    await openPanel(<Page />, new NetworkError());
    expect(screen.getByRole('alert')).toHaveTextContent(OFFLINE);

    onLine.mockReturnValue(true);
    const answer = holdNextCheck();
    await user.keyboard('{Enter}');
    expect(screen.getByRole('alert')).toHaveTextContent(OFFLINE);

    await act(async () => answer.reject(new NetworkError()));

    expect(await screen.findByText(STILL_UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText(OFFLINE)).not.toBeInTheDocument();
  });

  it('announces the connection anew at every failed retry', async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    await openPanel(<Page />, new NetworkError());
    const first = screen.getByText(OFFLINE);
    vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new NetworkError());

    await user.keyboard('{Enter}');

    const second = await screen.findByText(STILL_OFFLINE);
    expect(first).not.toBeInTheDocument();
    vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new NetworkError());
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByText(STILL_OFFLINE)).not.toBe(second));
  });

  it('names the service for an answer that came, although the browser is offline by now', async () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);

    await openPanel(<Page />, new ServerError());

    expect(screen.getByRole('alert')).toHaveTextContent(UNAVAILABLE);
  });

  it('keeps the panel and the focused button while the retry runs, and sends it once', async () => {
    const user = userEvent.setup();
    const button = await openPanel();
    const panel = screen.getByRole('main');
    const answer = holdNextCheck();

    await user.keyboard('{Enter}');

    expect(screen.getByRole('main')).toBe(panel);
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toBeEnabled();
    expect(button).toHaveTextContent('Trying again...');
    await user.keyboard('{Enter}');
    expect(api.getCurrentUser).toHaveBeenCalledTimes(2);

    await act(async () => answer.reject(new ServerError()));

    expect(await screen.findByText(STILL_UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
    expect(screen.getByRole('main')).toBe(panel);
    expect(button).toHaveFocus();
    expect(button).not.toHaveAttribute('aria-disabled');
    expect(button).toHaveTextContent('Try again');
  });

  it('puts a new paragraph into the alert at every failed retry, so that each is announced', async () => {
    const user = userEvent.setup();
    await openPanel();
    const alert = screen.getByRole('alert');
    vi.mocked(api.getCurrentUser).mockRejectedValue(new ServerError());
    await user.keyboard('{Enter}');
    const first = await screen.findByText(STILL_UNAVAILABLE);

    await user.keyboard('{Enter}');

    await waitFor(() => expect(screen.getByText(STILL_UNAVAILABLE)).not.toBe(first));
    expect(first).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toBe(alert);
    expect(alert).toContainElement(screen.getByText(STILL_UNAVAILABLE));
    expect(api.getCurrentUser).toHaveBeenCalledTimes(3);
  });

  it('goes on offering the retry after one that a newer check overtook', async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn().mockResolvedValue(false);
    render(<ServiceUnavailable failedChecks={3} offline={false} onRetry={onRetry} />);
    const button = screen.getByRole('button', { name: 'Try again' });

    await user.click(button);

    expect(onRetry).toHaveBeenCalledOnce();
    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
    expect(button).toHaveTextContent('Try again');
    expect(button).not.toHaveAttribute('aria-disabled');
  });

  it('hands the focus to the page a successful retry brings', async () => {
    const user = userEvent.setup();
    await openPanel();
    vi.mocked(api.getCurrentUser).mockResolvedValueOnce(createUser());

    await user.keyboard('{Enter}');

    await waitFor(() => expect(mainOf('The page')).toHaveFocus());
  });

  // The boundary of App: it shows the panel already, so React keeps the panel until the chunk
  // of the page has arrived.
  it('does not say that the service is still unavailable while the page of a successful retry loads', async () => {
    const user = userEvent.setup();
    const chunk = deferred<{ default: typeof Page }>();
    const LazyPage = lazy(() => chunk.promise);
    const button = await openPanel(<LazyPage />);
    const answer = holdNextCheck();
    await user.keyboard('{Enter}');

    await act(async () => answer.resolve(createUser()));

    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText(STILL_UNAVAILABLE)).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    // The check is over, the wait is not: the button does not offer another one.
    expect(button).toHaveTextContent('Trying again...');
    await user.keyboard('{Enter}');
    expect(api.getCurrentUser).toHaveBeenCalledTimes(2);

    await act(async () => chunk.resolve({ default: Page }));

    await waitFor(() => expect(mainOf('The page')).toHaveFocus());
  });

  it('offers the retry again when another check fails before the page has loaded', async () => {
    const user = userEvent.setup();
    const LazyPage = lazy(() => deferred<{ default: typeof Page }>().promise);
    const button = await openPanel(<LazyPage />);
    vi.mocked(api.getCurrentUser).mockResolvedValueOnce(createUser());
    await user.keyboard('{Enter}');
    expect(button).toHaveTextContent('Trying again...');
    vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new ServerError());
    const reportExpiry = vi.mocked(api.setOnSessionExpired).mock.lastCall?.[0];

    await act(async () => reportExpiry?.());

    expect(screen.getByText(STILL_UNAVAILABLE)).toBeInTheDocument();
    expect(button).toHaveTextContent('Try again');
    expect(button).not.toHaveAttribute('aria-disabled');
    expect(button).toHaveFocus();
  });

  it('gives way to a newer check that succeeds while the retry is still out', async () => {
    const user = userEvent.setup();
    await openPanel();
    holdNextCheck();
    await user.keyboard('{Enter}');
    vi.mocked(api.getCurrentUser).mockResolvedValueOnce(createUser());
    const reportExpiry = vi.mocked(api.setOnSessionExpired).mock.lastCall?.[0];

    await act(async () => reportExpiry?.());

    await waitFor(() => expect(mainOf('The page')).toHaveFocus());
  });

  it('hands the focus on through the placeholder of a page that is still loading', async () => {
    const user = userEvent.setup();
    const chunk = deferred<{ default: typeof Page }>();
    const LazyPage = lazy(() => chunk.promise);
    await openPanel(
      <Suspense fallback={<PageLoader />}>
        <LazyPage />
      </Suspense>
    );
    vi.mocked(api.getCurrentUser).mockResolvedValueOnce(createUser());

    await user.keyboard('{Enter}');

    await waitFor(() => expect(screen.getByRole('status', { name: /loading/i })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('main')).toHaveFocus());

    await act(async () => chunk.resolve({ default: Page }));

    await waitFor(() => expect(mainOf('The page')).toHaveFocus());
  });

  it('leads a retry that finds no session to the sign-in page, with the focus on it', async () => {
    const user = userEvent.setup();
    vi.mocked(api.getCurrentUser)
      .mockRejectedValueOnce(new ServerError())
      .mockRejectedValueOnce(new UnauthorizedError());
    render(
      <AuthProvider>
        <Routes>
          <Route
            path="/projects"
            element={
              <ProtectedRoute>
                <Page />
              </ProtectedRoute>
            }
          />
          <Route path="/login" element={<Page title="Sign in" />} />
        </Routes>
      </AuthProvider>,
      { initialEntries: ['/projects'] }
    );
    const button = await screen.findByRole('button', { name: 'Try again' });
    act(() => button.focus());

    await user.keyboard('{Enter}');

    await waitFor(() => expect(mainOf('Sign in')).toHaveFocus());
  });
});
