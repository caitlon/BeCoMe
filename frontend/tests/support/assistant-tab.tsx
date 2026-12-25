import { vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';
import { settleImports } from '@tests/support/lazy-chunk';

/** What became of the assistant's panel in the tab under test. */
export type Panel = 'is on screen' | 'threw' | 'did not load';

const counts: Record<Panel, number> = { 'is on screen': 0, threw: 0, 'did not load': 0 };

/** How many times the stand-ins of the panel have got to that state in this test. */
export const reached = (state: Panel) => counts[state];

// Registered anew for each test: the stand-ins import the fresh AuthContext after resetModules.
function mockPageAndPanel(state: Panel) {
  vi.doMock('@/pages/Landing', async () => {
    const { useAuth } = await import('@/contexts/AuthContext');
    function Landing() {
      const { user, status, refreshUser, logout } = useAuth();
      return (
        <main id="main-content" tabIndex={-1}>
          <p>
            {status}: {user?.id ?? 'nobody'}
          </p>
          <button type="button" onClick={() => void refreshUser()}>check again</button>
          <button type="button" onClick={() => void logout()}>sign out</button>
        </main>
      );
    }
    return { default: Landing };
  });
  vi.doMock('@/components/assistant/AssistantPanel', () => ({
    AssistantPanel: () => {
      if (state === 'threw') {
        counts.threw += 1;
        throw new Error('panel failed');
      }
      counts['is on screen'] += 1;
      return null;
    },
  }));
  if (state === 'did not load') {
    vi.doMock('@/components/assistant/AssistantRoot', () => {
      counts['did not load'] += 1;
      throw new Error('chunk failed');
    });
  } else {
    vi.doUnmock('@/components/assistant/AssistantRoot');
  }
}

/** Renders the real App around the stand-ins, and waits until the landing page shows the session. */
export async function renderApp(state: Panel = 'is on screen', session = 'authenticated: user-a') {
  mockPageAndPanel(state);
  const { default: App } = await import('@/App');
  const view = render(<App />);
  await settleImports();
  await screen.findByText(session);
  return view;
}

/**
 * A fresh build with the assistant, an empty session storage and a second tab: a bare channel of
 * the given name on the same fake bus. For `beforeEach`; `close` is for `afterEach`.
 */
export function openAssistantTabs(channel: 'become-assistant' | 'become-auth') {
  vi.resetModules();
  vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
  FakeBroadcastChannel.reset();
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  window.sessionStorage.clear();
  for (const state of Object.keys(counts) as Panel[]) counts[state] = 0;
  const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
  const otherTab = new FakeBroadcastChannel(channel);
  return {
    otherTab,
    close: () => {
      otherTab.close();
      consoleError.mockRestore();
      window.sessionStorage.clear();
      vi.unstubAllGlobals();
      vi.unstubAllEnvs();
    },
  };
}
