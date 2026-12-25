import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createUser } from '@tests/factories/user';
import { openAssistantTabs, reached, renderApp } from '@tests/support/assistant-tab';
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
vi.mock('@/components/assistant/useAssistantConfig', () => ({
  useAssistantConfig: () => ({ isSuccess: true, data: { enabled: true, mode: 'chat' } }),
}));

const STORED = 'assistant-chat:v1:user-a:general';
const UNRELATED = 'unrelated';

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
  let tabs: ReturnType<typeof openAssistantTabs>;

  beforeEach(() => {
    tabs = openAssistantTabs('become-auth');
    window.sessionStorage.setItem(STORED, '[]');
    window.sessionStorage.setItem(UNRELATED, 'stays');
    transport.getCurrentUser.mockReset().mockResolvedValue(createUser({ id: 'user-a' }));
    transport.logout.mockReset().mockResolvedValue(undefined);
    transport.setOnSessionExpired.mockReset();
  });

  afterEach(() => {
    tabs.close();
  });

  it.each([
    { away: 'threw', ending: 'the user signs out on the same page', end: signOutHere },
    { away: 'did not load', ending: 'the user signs out on the same page', end: signOutHere },
    { away: 'threw', ending: 'the session is refused', end: refuseSession },
    { away: 'threw', ending: 'another tab signs out', end: signOutInAnotherTab },
    { away: 'threw', ending: 'the probe finds another account', end: signInAnotherAccount },
  ] as const)('is cleared when the panel $away and $ending', async ({ away, end }) => {
    await renderApp(away);
    await waitFor(() => expect(reached(away)).toBeGreaterThan(0));
    expect(storedKeys()).toContain(STORED);

    await end(tabs.otherTab);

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
      await renderApp(away, `authenticated: ${found}`);
      await waitFor(() => expect(reached(away)).toBeGreaterThan(0));

      expect(storedKeys().sort()).toEqual([...left, UNRELATED].sort());
    }
  );
});
