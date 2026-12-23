import { describe, it, expect, vi, beforeEach, afterEach, type MockInstance } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { createUser } from '@tests/factories/user';
import { deferred, type Deferred } from '@tests/support/deferred';
import { settleImports } from '@tests/support/lazy-chunk';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';
import { framerMotionMock } from '@tests/utils';

// The real App, router and AuthProvider around stand-ins for the landing page, the transport and
// the panel. The project was left or deleted while the tab was closed, so no message about it
// arrives: the tab reads the project list once a session starts.
const transport = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  getProjects: vi.fn(),
  setOnSessionExpired: vi.fn(),
}));
vi.mock('@/lib/api', () => ({ api: transport }));
vi.mock('framer-motion', () => framerMotionMock);
vi.mock('@sentry/react', () => ({ captureException: vi.fn() }));
vi.mock('@/components/assistant/useAssistantConfig', () => ({
  useAssistantConfig: () => ({ isSuccess: true, data: { enabled: true, mode: 'chat' } }),
}));

const panel = vi.hoisted(() => ({ rendered: 0, threw: 0, chunkFailed: 0 }));

type Panel = 'is on screen' | 'threw' | 'did not load';

const KEPT_ID = '0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e';
const GONE_ID = '3f2a9c1e-7b4d-4e8a-9c2f-1a5b6d7e8f90';
const LATE_ID = '7c8d9e0f-1a2b-4c3d-9e4f-5a6b7c8d9e0f';
const keyOf = (userId: string, projectId: string) => `assistant-chat:v1:${userId}:${projectId}`;
const GENERAL = keyOf('user-a', 'general');
const KEPT = keyOf('user-a', KEPT_ID);
const GONE = keyOf('user-a', GONE_ID);
const UNRELATED = 'unrelated';

// Registered anew for each test: the stand-ins import the fresh AuthContext after resetModules.
function mockPageAndPanel(state: Panel) {
  vi.doMock('@/pages/Landing', async () => {
    const { useAuth } = await import('@/contexts/AuthContext');
    function Landing() {
      const { user, status } = useAuth();
      return (
        <main id="main-content" tabIndex={-1}>
          <p>
            {status}: {user?.id ?? 'nobody'}
          </p>
        </main>
      );
    }
    return { default: Landing };
  });
  vi.doMock('@/components/assistant/AssistantPanel', () => ({
    AssistantPanel: () => {
      if (state === 'threw') {
        panel.threw += 1;
        throw new Error('panel failed');
      }
      panel.rendered += 1;
      return null;
    },
  }));
  if (state === 'did not load') {
    vi.doMock('@/components/assistant/AssistantRoot', () => {
      panel.chunkFailed += 1;
      throw new Error('chunk failed');
    });
  } else {
    vi.doUnmock('@/components/assistant/AssistantRoot');
  }
}

const reached: Record<Panel, () => number> = {
  'is on screen': () => panel.rendered,
  threw: () => panel.threw,
  'did not load': () => panel.chunkFailed,
};

const store = (...keys: string[]) => keys.forEach((key) => window.sessionStorage.setItem(key, '[]'));
const stored = (key: string) => window.sessionStorage.getItem(key) !== null;
const listOf = (...ids: string[]) => ids.map((id) => ({ id }));
const manyProjects = (count: number) =>
  listOf(...Array.from({ length: count }, (_, i) => `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`));

async function renderApp(state: Panel = 'is on screen') {
  mockPageAndPanel(state);
  const { default: App } = await import('@/App');
  const view = render(<App />);
  await settleImports();
  await screen.findByText('authenticated: user-a');
  return view;
}

/** Makes the next project list wait until the test answers it. */
function holdTheList(): Deferred<Array<{ id: string }>> {
  const list = deferred<Array<{ id: string }>>();
  transport.getProjects.mockReturnValueOnce(list.promise);
  return list;
}

async function answer(list: Deferred<Array<{ id: string }>>, projects: Array<{ id: string }>) {
  await act(async () => list.resolve(projects));
}

describe('a project left or deleted while the tab was closed', () => {
  let consoleError: MockInstance;
  let otherTab: FakeBroadcastChannel;

  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    FakeBroadcastChannel.reset();
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    otherTab = new FakeBroadcastChannel('become-auth');
    window.sessionStorage.clear();
    transport.getCurrentUser.mockReset().mockResolvedValue(createUser({ id: 'user-a' }));
    transport.getProjects.mockReset().mockResolvedValue([]);
    transport.setOnSessionExpired.mockReset();
    panel.rendered = 0;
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

  it.each(['is on screen', 'threw', 'did not load'] as const)(
    'has its conversation erased once the session starts, when the panel %s',
    async (state) => {
      store(GENERAL, KEPT, GONE, UNRELATED);
      transport.getProjects.mockResolvedValue(listOf(KEPT_ID));

      await renderApp(state);

      await waitFor(() => expect(stored(GONE)).toBe(false));
      await waitFor(() => expect(reached[state]()).toBeGreaterThan(0));
      expect([GENERAL, KEPT, UNRELATED].filter(stored)).toEqual([GENERAL, KEPT, UNRELATED]);
      expect(transport.getProjects).toHaveBeenCalledExactlyOnceWith({ limit: 100 });
      // Every tab checks for itself when its session starts, so it tells nobody.
      expect(FakeBroadcastChannel.posted).toEqual([]);
    }
  );

  it.each([
    { held: 'nothing', keys: [] },
    { held: 'the general conversation only', keys: [GENERAL, UNRELATED] },
    { held: 'a key whose last part is no project id', keys: [keyOf('user-a', 'project-of-a')] },
  ])('asks for no project list when the tab holds $held', async ({ keys }) => {
    store(...keys);

    await renderApp();

    expect(transport.getProjects).not.toHaveBeenCalled();
    expect(keys.filter(stored)).toEqual(keys);
  });

  it.each([
    { count: 100, outcome: 'keeps', kept: true },
    { count: 99, outcome: 'erases', kept: false },
  ])('$outcome an unlisted conversation when the list holds $count projects', async ({ count, kept }) => {
    store(GONE);
    const list = holdTheList();
    await renderApp();

    await answer(list, manyProjects(count));

    expect(stored(GONE)).toBe(kept);
  });

  it('erases nothing when the list cannot be read', async () => {
    store(GONE);
    const list = holdTheList();
    await renderApp();

    const { NetworkError } = await import('@/lib/errors');
    await act(async () => list.reject(new NetworkError()));

    expect(transport.getProjects).toHaveBeenCalledOnce();
    expect(stored(GONE)).toBe(true);
  });

  it.each(['user-a', 'user-b'])(
    'leaves alone the conversation of %s who signed in after the list was asked for',
    async (nextUser) => {
      store(GONE);
      const list = holdTheList();
      await renderApp();

      await act(async () => otherTab.postMessage({ type: 'signed-out' }));
      transport.getCurrentUser.mockResolvedValue(createUser({ id: nextUser }));
      await act(async () => otherTab.postMessage({ type: 'signed-in' }));
      await screen.findByText(`authenticated: ${nextUser}`);
      store(keyOf(nextUser, GONE_ID));
      await answer(list, []);

      expect(stored(keyOf(nextUser, GONE_ID))).toBe(true);
    }
  );

  it('keeps a conversation first stored after the list was asked for', async () => {
    store(GONE);
    const list = holdTheList();
    await renderApp();

    store(keyOf('user-a', LATE_ID));
    await answer(list, []);

    expect(stored(GONE)).toBe(false);
    expect(stored(keyOf('user-a', LATE_ID))).toBe(true);
  });

  it('does nothing with a list that arrives after the app is gone', async () => {
    store(GONE);
    const list = holdTheList();
    const view = await renderApp();

    view.unmount();
    await answer(list, []);

    expect(stored(GONE)).toBe(true);
  });
});
