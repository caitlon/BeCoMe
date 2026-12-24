import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createUser } from '@tests/factories/user';
import { settleImports } from '@tests/support/lazy-chunk';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';
import { framerMotionMock } from '@tests/utils';

// The real App, router and AuthProvider around stand-ins for the landing page, the transport and
// the panel, with the panel away: it threw, or its chunk did not load.
const transport = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  setOnSessionExpired: vi.fn(),
  sessionChanged: vi.fn(),
}));
vi.mock('@/lib/api', () => ({ api: transport }));
vi.mock('framer-motion', () => framerMotionMock);
vi.mock('@sentry/react', () => ({ captureException: vi.fn() }));
vi.mock('@/components/assistant/useAssistantConfig', () => ({
  useAssistantConfig: () => ({ isSuccess: true, data: { enabled: true, mode: 'chat' } }),
}));

const panel = vi.hoisted(() => ({ threw: 0, chunkFailed: 0 }));

const STORED = 'assistant-chat:v1:user-a:general';
const UNRELATED = 'unrelated';

// Registered anew for each test: the stand-ins import the fresh AuthContext after resetModules.
function mockPageAndPanel(away: 'threw' | 'did not load') {
  vi.doMock('@/pages/Landing', async () => {
    const { useAuth } = await import('@/contexts/AuthContext');
    function Landing() {
      const { user, logout } = useAuth();
      return (
        <main id="main-content" tabIndex={-1}>
          <p>signed in as {user?.id ?? 'nobody'}</p>
          <button type="button" onClick={() => void logout()}>sign out</button>
        </main>
      );
    }
    return { default: Landing };
  });
  vi.doMock('@/components/assistant/AssistantPanel', () => ({
    AssistantPanel: () => {
      panel.threw += 1;
      throw new Error('panel failed');
    },
  }));
  if (away === 'did not load') {
    vi.doMock('@/components/assistant/AssistantRoot', () => {
      panel.chunkFailed += 1;
      throw new Error('chunk failed');
    });
  } else {
    vi.doUnmock('@/components/assistant/AssistantRoot');
  }
}

async function signOutHere() {
  await userEvent.click(screen.getByRole('button', { name: 'sign out' }));
}

async function refuseSession() {
  const { UnauthorizedError } = await import('@/lib/errors');
  transport.getCurrentUser.mockRejectedValue(new UnauthorizedError());
  const onSessionExpired = transport.setOnSessionExpired.mock.lastCall![0] as () => void;
  await act(async () => onSessionExpired());
}

async function signOutInAnotherTab(otherTab: FakeBroadcastChannel) {
  await act(async () => otherTab.postMessage({ type: 'signed-out' }));
}

async function signInAnotherAccount(otherTab: FakeBroadcastChannel) {
  transport.getCurrentUser.mockResolvedValue(createUser({ id: 'user-b' }));
  await act(async () => otherTab.postMessage({ type: 'signed-in' }));
}

function storedKeys() {
  return Array.from({ length: window.sessionStorage.length }, (_, i) => window.sessionStorage.key(i));
}

describe('the stored conversation when the panel is away', () => {
  let consoleError: MockInstance;
  let otherTab: FakeBroadcastChannel;

  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    FakeBroadcastChannel.reset();
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    otherTab = new FakeBroadcastChannel('become-auth');
    window.sessionStorage.clear();
    window.sessionStorage.setItem(STORED, '[]');
    window.sessionStorage.setItem(UNRELATED, 'stays');
    transport.getCurrentUser.mockReset().mockResolvedValue(createUser({ id: 'user-a' }));
    transport.logout.mockReset().mockResolvedValue(undefined);
    transport.setOnSessionExpired.mockReset();
    panel.threw = 0;
    panel.chunkFailed = 0;
    consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    otherTab.close();
    consoleError.mockRestore();
    window.sessionStorage.clear();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it.each([
    { away: 'threw', ending: 'the user signs out on the same page', end: signOutHere },
    { away: 'did not load', ending: 'the user signs out on the same page', end: signOutHere },
    { away: 'threw', ending: 'the session is refused', end: refuseSession },
    { away: 'threw', ending: 'another tab signs out', end: signOutInAnotherTab },
    { away: 'threw', ending: 'the probe finds another account', end: signInAnotherAccount },
  ] as const)('is cleared when the panel $away and $ending', async ({ away, end }) => {
    mockPageAndPanel(away);
    const { default: App } = await import('@/App');
    render(<App />);
    await settleImports();
    await screen.findByText('signed in as user-a');
    await waitFor(() => expect(away === 'threw' ? panel.threw : panel.chunkFailed).toBeGreaterThan(0));
    expect(storedKeys()).toContain(STORED);

    await end(otherTab);

    await waitFor(() => expect(storedKeys()).toEqual([UNRELATED]));
  });

  // A tab that was closed or discarded while its account's session ended has heard nothing: its
  // first probe holds no user, so no sign-out is announced.
  it.each([
    { away: 'did not load', found: 'user-b', left: ['assistant-chat:v1:user-b:general'] },
    { away: 'threw', found: 'user-a', left: [STORED, 'assistant-chat:v1:user-a:project-1'] },
  ] as const)(
    'keeps only the conversations of $found when the first probe finds them and the panel $away',
    async ({ away, found, left }) => {
      window.sessionStorage.setItem('assistant-chat:v1:user-a:project-1', '[]');
      window.sessionStorage.setItem('assistant-chat:v1:user-b:general', '[]');
      window.sessionStorage.setItem('assistant-chat:user-a:general', '[]');
      transport.getCurrentUser.mockResolvedValue(createUser({ id: found }));
      mockPageAndPanel(away);
      const { default: App } = await import('@/App');
      render(<App />);
      await settleImports();
      await screen.findByText(`signed in as ${found}`);
      await waitFor(() => expect(away === 'threw' ? panel.threw : panel.chunkFailed).toBeGreaterThan(0));

      expect(storedKeys().sort()).toEqual([...left, UNRELATED].sort());
    }
  );
});
