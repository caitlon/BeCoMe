import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { settleImports } from '@tests/support/lazy-chunk';
import { deferred } from '@tests/support/deferred';

const auth = vi.hoisted(() => ({ signedIn: true }));
vi.mock('@/pages/Landing', () => ({ default: () => <div data-testid="landing" /> }));
vi.mock('@/contexts/AuthContext', () => ({
  registerSignOutListener: () => () => {},
  registerSignInListener: () => () => {},
  AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useAuth: () => ({ isAuthenticated: auth.signedIn }),
}));
vi.mock('@/components/layout/Navbar', () => ({ Navbar: () => null }));
const root = vi.hoisted(() => ({ throws: false }));
vi.mock('@/components/assistant/AssistantRoot', async () => {
  const { useLocation } = await import('react-router');
  function AssistantRootStub() {
    // useLocation throws outside a router, so rendering at all proves the mount point.
    const { pathname } = useLocation();
    if (root.throws) throw new Error('panel failed');
    return <div data-testid="assistant-root">{pathname}</div>;
  }
  return { default: AssistantRootStub };
});

describe('App assistant mount', () => {
  beforeEach(() => {
    vi.resetModules();
    root.throws = false;
    auth.signedIn = true;
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.doUnmock('@/pages/About');
    globalThis.history.pushState({}, '', '/');
  });

  it('mounts the assistant inside the router and outside the routes in a build with the flag', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    const { default: App } = await import('@/App');

    render(<App />);
    await settleImports();

    expect(screen.getByTestId('assistant-root')).toHaveTextContent('/');
    expect(screen.getByTestId('landing')).toBeInTheDocument();
  });

  it("does not wait for the page's chunk where there is no server HTML to hydrate", async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    const pageChunk = deferred<void>();
    vi.doMock('@/pages/About', async () => {
      await pageChunk.promise;
      return { default: () => <div data-testid="about" /> };
    });
    globalThis.history.pushState({}, '', '/about');
    const { default: App } = await import('@/App');

    render(<App />);
    await act(async () => {
      await import('@/components/assistant/AssistantRoot');
    });

    expect(screen.getByTestId('assistant-root')).toHaveTextContent('/about');
    expect(screen.queryByTestId('about')).not.toBeInTheDocument();
    await act(async () => {
      pageChunk.resolve();
      await import('@/pages/About');
    });
  });

  it('keeps the app on screen when the assistant fails to render', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    root.throws = true;
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { default: App } = await import('@/App');

    render(<App />);
    await settleImports();

    expect(screen.getByTestId('landing')).toBeInTheDocument();
    expect(screen.queryByTestId('assistant-root')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(consoleError).toHaveBeenCalledWith('[ERROR] React rendering error', expect.objectContaining({ error: 'panel failed' }));
    consoleError.mockRestore();
  });

  it('mounts nothing of it for a visitor who has not signed in', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    auth.signedIn = false;
    const { default: App } = await import('@/App');

    render(<App />);
    await settleImports();

    expect(screen.getByTestId('landing')).toBeInTheDocument();
    expect(screen.queryByTestId('assistant-root')).not.toBeInTheDocument();
  });

  it('mounts nothing of it in a build without the flag', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', '');
    const { default: App } = await import('@/App');

    render(<App />);
    await settleImports();

    expect(screen.getByTestId('landing')).toBeInTheDocument();
    expect(screen.queryByTestId('assistant-root')).not.toBeInTheDocument();
  });
});
