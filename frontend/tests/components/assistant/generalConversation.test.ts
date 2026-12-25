import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';
import { useAssistantChat } from '@/components/assistant/useAssistantChat';
import type { AssistantChatResponse } from '@/types/api';

const mockStreamAssistantMessage = vi.fn();
vi.mock('@/components/assistant/assistant-api', () => ({
  streamAssistantMessage: (...args: unknown[]) => mockStreamAssistantMessage(...args),
}));

const answerWith = (answer: string) =>
  ({ answer, sources: [], tools_used: [] }) as unknown as AssistantChatResponse;
let answer = '';
vi.mock('@/components/assistant/sse', () => ({
  readAssistantSseStream: async function* () {
    yield { type: 'done', response: answerWith(answer) };
  },
}));

type Props = { projectId: string | null; userId: string };

/** Asks one question where the panel stands and returns the body that was sent. */
async function ask(chat: { current: ReturnType<typeof useAssistantChat> }, text: string) {
  answer = `answer to ${text}`;
  act(() => chat.current.setDraft(text));
  await act(() => chat.current.sendMessage());
  await waitFor(() => expect(chat.current.isPending).toBe(false));
  return mockStreamAssistantMessage.mock.lastCall![0] as Record<string, unknown>;
}

type Place = Props['projectId'];

function openAt(projectId: Place) {
  const view = renderHook((p: Props) => useAssistantChat(p), { initialProps: { projectId, userId: 'u1' } });
  const goTo = (next: Place) => view.rerender({ projectId: next, userId: 'u1' });
  const type = (text: string) => act(() => view.result.current.setDraft(text));
  return { chat: view.result, goTo, type };
}

describe('the unsent text', () => {
  beforeEach(() => {
    mockStreamAssistantMessage.mockReset().mockResolvedValue({ body: {} });
    window.sessionStorage.clear();
  });

  it.each<[string, Place, Place]>([
    ['a project and the general window', 'p1', null],
    ['two projects', 'p1', 'p2'],
  ])('belongs to one conversation of %s, and waits there', (_name, first, second) => {
    const { chat, goTo, type } = openAt(first);
    type('typed in the first');

    goTo(second);
    expect(chat.current.draft).toBe('');
    type('typed in the second');

    goTo(first);
    expect(chat.current.draft).toBe('typed in the first');
    goTo(second);
    expect(chat.current.draft).toBe('typed in the second');
  });

  it('of a refused question stays in its project, and the general window sends nothing of it', async () => {
    const { chat, goTo } = openAt('p1');
    mockStreamAssistantMessage.mockRejectedValueOnce(new Error('refused'));
    await ask(chat, 'project secret');
    expect(chat.current.draft).toBe('project secret');

    goTo(null);
    await act(() => chat.current.sendMessage());
    expect(mockStreamAssistantMessage).toHaveBeenCalledOnce();
    expect(JSON.stringify(await ask(chat, 'general one'))).not.toContain('project secret');

    goTo('p1');
    expect(chat.current.draft).toBe('project secret');
  });

  it('goes to the general window when the person asks without the project', () => {
    const { chat, goTo, type } = openAt(null);
    type('typed there before');
    goTo('p1');
    type('the same question');

    act(() => chat.current.takeDraftToGeneral());
    expect(chat.current.draft).toBe('');
    goTo(null);

    expect(chat.current.draft).toBe('the same question');
  });

  it('of a question that fails after the person has gone elsewhere does not follow them', async () => {
    const { chat, goTo, type } = openAt('p1');
    let refuse = (_error: Error) => {};
    mockStreamAssistantMessage.mockReturnValueOnce(new Promise((_resolve, reject) => (refuse = reject)));
    type('project secret');
    act(() => void chat.current.sendMessage());

    goTo(null);
    await act(async () => refuse(new Error('refused')));

    expect(chat.current.draft).toBe('');
  });

  it.each(['', ' \n '])('of the general window stays when there is only "%s" to take along', (nothing) => {
    const { chat, goTo, type } = openAt(null);
    type('typed there before');
    goTo('p1');
    type(nothing);

    act(() => chat.current.takeDraftToGeneral());
    goTo(null);

    expect(chat.current.draft).toBe('typed there before');
  });

  it('of a refused question comes back into a box that holds only blanks', async () => {
    const { chat, type } = openAt('p1');
    let refuse = (_error: Error) => {};
    mockStreamAssistantMessage.mockReturnValueOnce(new Promise((_resolve, reject) => (refuse = reject)));
    type('refused');
    act(() => void chat.current.sendMessage());
    type(' \n ');

    await act(async () => refuse(new Error('refused')));

    expect(chat.current.draft).toBe('refused');
  });

  it('is reported while it waits in any conversation, and blanks are not a text', () => {
    const { chat, goTo, type } = openAt('p1');
    type(' \n ');
    expect(chat.current.hasUnsentText).toBe(false);

    type('waiting');
    goTo(null);
    expect(chat.current).toMatchObject({ draft: '', hasUnsentText: true });
  });

  it('is kept nowhere in the browser storage', () => {
    const { goTo, type } = openAt('p1');
    type('not sent');
    goTo(null);

    expect(window.sessionStorage).toHaveLength(0);
    expect(JSON.stringify({ ...localStorage })).not.toContain('not sent');
  });
});

// The server records a question sent from the general conversation, its history included
// (_may_record in api/assistant/agent/tracing.py), and nothing asked about a project. That holds
// only while no message of a project's conversation goes out with a general question.
describe('the general conversation', () => {
  beforeEach(() => {
    mockStreamAssistantMessage.mockReset().mockResolvedValue({ body: {} });
    window.sessionStorage.clear();
  });

  it('sends nothing of a project conversation, in the open panel or after a reload', async () => {
    const general: Props = { projectId: null, userId: 'u1' };
    const { result, rerender, unmount } = renderHook((p: Props) => useAssistantChat(p), {
      initialProps: general,
    });
    await ask(result, 'general one');
    rerender({ projectId: 'p1', userId: 'u1' });
    await ask(result, 'project secret');

    rerender(general);
    const here = await ask(result, 'general two');
    unmount();
    const reloaded = renderHook((p: Props) => useAssistantChat(p), { initialProps: general });
    const after = await ask(reloaded.result, 'general three');

    for (const body of [here, after]) {
      expect(body.project_id).toBeNull();
      expect(JSON.stringify(body)).toContain('general one');
      expect(JSON.stringify(body)).not.toContain('project secret');
    }
  });
});
