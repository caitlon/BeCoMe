import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { createUser } from '@tests/factories/user';
import { settleImports } from '@tests/support/lazy-chunk';
import { framerMotionMock } from '@tests/utils';

// The real router, routes, navbar, header slot and AssistantRoot around stand-ins for the pages
// and the panel.
const page = vi.hoisted(() => (name: string) => ({
  default: () => <main id="main-content" tabIndex={-1}>{name} page</main>,
}));
vi.mock('@/pages/Landing', () => page('landing'));
vi.mock('@/pages/About', () => page('about'));
vi.mock('@/pages/FAQ', () => page('faq'));

const auth = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
vi.mock('@/contexts/AuthContext', () => ({
  AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useAuth: () => auth.current,
  registerSignOutListener: () => () => {},
  registerSignInListener: () => () => {},
}));
vi.mock('framer-motion', () => framerMotionMock);

// Hoisted so the same spy survives vi.resetModules() and reaches the re-imported modules.
const reporting = vi.hoisted(() => ({ reportError: vi.fn(), startErrorReporting: vi.fn() }));
vi.mock('@/lib/error-reporting', () => reporting);

vi.mock('@/components/assistant/useAssistantConfig', () => ({
  useAssistantConfig: () => ({ isSuccess: true, data: { enabled: true, mode: 'chat' } }),
}));

// `failedOn` names the pages on which the panel reached a render that throws.
const panel = vi.hoisted(() => ({ throws: false, mounts: 0, failedOn: new Set<string>() }));
vi.mock('@/components/assistant/AssistantPanel', async () => {
  const { useEffect } = await import('react');
  function AssistantPanelStandIn() {
    useEffect(() => {
      panel.mounts += 1;
    }, []);
    if (panel.throws) {
      panel.failedOn.add(window.location.pathname);
      throw new Error('panel failed');
    }
    return <textarea aria-label="draft" />;
  }
  return { AssistantPanel: AssistantPanelStandIn };
});

async function openLanding() {
  const { default: App } = await import('@/App');
  const view = render(<App />);
  await settleImports();
  return { user: userEvent.setup(), App, ...view };
}

async function follow(user: ReturnType<typeof userEvent.setup>, link: string) {
  await user.click(screen.getByRole('link', { name: link }));
  await settleImports();
}

const onPage = (name: string) => expect(screen.getByRole('main')).toHaveTextContent(`${name} page`);
// The navbar holds one header slot for wide screens and one for narrow ones.
const headerButtons = () => screen.queryAllByRole('button', { name: 'Assistant' });

describe('the assistant panel across navigations', () => {
  let consoleError: MockInstance;

  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    auth.current = {
      isAuthenticated: true,
      status: 'authenticated',
      user: createUser(),
      refreshUser: vi.fn(),
      logout: vi.fn(),
    };
    panel.throws = false;
    panel.mounts = 0;
    panel.failedOn.clear();
    reporting.reportError.mockClear();
    consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    consoleError.mockRestore();
    vi.unstubAllEnvs();
    window.history.replaceState(null, '', '/');
  });

  it('brings back a panel that failed to render on the next page, and not before', async () => {
    panel.throws = true;
    const { user, App, rerender } = await openLanding();

    expect([...panel.failedOn]).toEqual(['/']);
    onPage('landing');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    panel.throws = false;
    rerender(<App />);
    await settleImports();

    expect(screen.queryByRole('textbox', { name: 'draft' })).not.toBeInTheDocument();
    expect(headerButtons()).toHaveLength(0);

    await follow(user, 'About');

    onPage('about');
    expect(screen.getByRole('textbox', { name: 'draft' })).toBeInTheDocument();
    expect(headerButtons()).toHaveLength(2);
  });

  it('keeps the draft of a healthy panel across a navigation', async () => {
    const { user } = await openLanding();
    const draft = screen.getByRole('textbox', { name: 'draft' });
    await user.type(draft, 'half a question');

    await follow(user, 'About');

    onPage('about');
    expect(screen.getByRole('textbox', { name: 'draft' })).toBe(draft);
    expect(draft).toHaveValue('half a question');
    expect(panel.mounts).toBe(1);
  });

  it('reports a panel that fails on page after page once', async () => {
    panel.throws = true;
    const { user } = await openLanding();

    await follow(user, 'About');
    await follow(user, 'FAQ');

    onPage('faq');
    expect([...panel.failedOn]).toEqual(['/', '/about', '/faq']);
    expect(reporting.reportError).toHaveBeenCalledTimes(1);
  });
});
