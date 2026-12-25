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
