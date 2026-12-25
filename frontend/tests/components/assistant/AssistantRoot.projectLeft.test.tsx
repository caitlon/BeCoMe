import { describe, it, expect, vi, beforeEach, afterEach, afterAll } from 'vitest';

// The assistant hooks are chosen when components/assistant is first imported, so the
// flag is set before any import below runs.
vi.hoisted(() => vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true'));

// The stub above must not outlive this file.
afterAll(() => {
  vi.unstubAllEnvs();
});

import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import '@/i18n';
import { useProjectsLeftElsewhere } from '@/components/assistant';
import AssistantRoot from '@/components/assistant/AssistantRoot';
import { STORAGE_PREFIX } from '@/components/assistant/history-storage';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { AssistantUIProvider, useAssistantUI } from '@/contexts/AssistantUIContext';
import { HttpError } from '@/lib/errors';
import { deferred } from '@tests/support/deferred';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';

// The real AuthProvider, root, panel, chat hook and stream reader, with the listener that
// App.tsx mounts. Only the transport and the config are replaced.
vi.mock('@/hooks/use-media-query', () => ({ useMediaQuery: () => true }));
const mockGetProjects = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    getCurrentUser: () => Promise.resolve({ id: 'user-a', email: 'a@example.com', first_name: 'A' }),
    getProjects: (...args: unknown[]) => mockGetProjects(...args),
    setOnSessionExpired: () => undefined,
    sessionChanged: () => undefined,
  },
}));
vi.mock('@/components/assistant/useAssistantConfig', () => ({
  useAssistantConfig: () => ({ isSuccess: true, data: { enabled: true, model: 'x', mode: 'workflow' } }),
}));
const mockStream = vi.fn();
vi.mock('@/components/assistant/assistant-api', () => ({
  streamAssistantMessage: (...args: unknown[]) => mockStream(...args),
}));

const PROJECT = '3f2a9c1e-7b4d-4e8a-9c2f-1a5b6d7e8f90';
const STORED = `${STORAGE_PREFIX}:user-a:${PROJECT}`;
const LEFT = { type: 'project-left', projectId: PROJECT };

function Harness() {
  useProjectsLeftElsewhere();
  const { user } = useAuth();
  const { openAssistant, projectId } = useAssistantUI();
  return (
    <>
      {user && <button onClick={() => openAssistant(PROJECT)}>open</button>}
      <output aria-label="panel project">{projectId ?? 'none'}</output>
    </>
  );
}

async function ask() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AuthProvider>
        <MemoryRouter>
          <AssistantUIProvider>
            <Harness />
            <AssistantRoot />
          </AssistantUIProvider>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
  await userEvent.click(await screen.findByRole('button', { name: 'open' }));
  await userEvent.type(await screen.findByRole('textbox', { name: 'Ask a question…' }), 'Who disagrees?{Enter}');
}

describe('AssistantRoot and a project that is left', () => {
  let otherTab: FakeBroadcastChannel;

  beforeEach(() => {
    FakeBroadcastChannel.reset();
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    window.sessionStorage.clear();
    mockStream.mockReset();
    mockGetProjects.mockReset();
    otherTab = new FakeBroadcastChannel('become-assistant');
  });

  afterEach(() => {
    otherTab.close();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  // The tab asks for the project list only when it holds the project's conversation as the
  // session starts, so that case stores one before the app is rendered.
  it.each([
    {
      news: 'another tab leaves the project',
      arrange: () => () => otherTab.postMessage(LEFT),
    },
    {
      news: 'the project list read at sign-in no longer holds it',
      arrange: () => {
        const list = deferred<never[]>();
        mockGetProjects.mockReturnValue(list.promise);
        window.sessionStorage.setItem(STORED, '[]');
        return () => list.resolve([]);
      },
    },
    {
      news: 'the project list read on a return to the tab no longer holds it',
      arrange: () => {
        mockGetProjects.mockResolvedValueOnce([{ id: PROJECT }]).mockResolvedValue([]);
        window.sessionStorage.setItem(STORED, '[]');
        return () => {
          vi.setSystemTime(Date.now() + 5 * 60_000);
          window.dispatchEvent(new Event('focus'));
        };
      },
    },
  ])('erases the conversation under a running answer when $news', async ({ arrange }) => {
    const tell = arrange();
    let answer!: ReadableStreamDefaultController<Uint8Array>;
    mockStream.mockResolvedValue({
      body: new ReadableStream<Uint8Array>({
        start(controller) {
          answer = controller;
        },
      }),
    } as Response);
    await ask();
    const send = (text: string) =>
      act(async () => {
        // The panel may have cancelled the stream by now, and a cancelled stream takes no more.
        try {
          answer.enqueue(new TextEncoder().encode(`event: token\ndata: ${JSON.stringify({ text })}\n\n`));
          answer.close();
        } catch {
          // Nobody reads it any more.
        }
      });
    await waitFor(() => expect(window.sessionStorage.getItem(STORED)).toContain('Who disagrees?'));

    await act(async () => tell());

    expect(window.sessionStorage.getItem(STORED)).toBeNull();
    expect(screen.getByRole('status', { name: 'panel project' })).toHaveTextContent('none');
    await send('Expert B does.');
    expect(window.sessionStorage.getItem(STORED)).toBeNull();
    expect(screen.queryByText('Who disagrees?')).not.toBeInTheDocument();
  });

  // An API redeployed with the assistant switched off answers 404 too, and the failed turn stays
  // in memory, so the feed finds it again each time the panel is opened.
  it('removes on a 404 of the feed in its own tab only, also when the panel is opened again', async () => {
    mockStream.mockRejectedValue(new HttpError('Not found', 404));

    await ask();

    expect(await screen.findByText('This project is not available.')).toBeInTheDocument();
    await waitFor(() => expect(window.sessionStorage.getItem(STORED)).toBeNull());
    expect(screen.getByRole('status', { name: 'panel project' })).toHaveTextContent(PROJECT);
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('log')).not.toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'open' }));

    expect(await screen.findByText('This project is not available.')).toBeInTheDocument();
    expect(FakeBroadcastChannel.posted).toEqual([]);
  });
});
