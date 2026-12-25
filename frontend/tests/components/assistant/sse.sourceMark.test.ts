import { describe, it, expect } from 'vitest';
import { readAssistantSseStream } from '@/components/assistant/sse';
import type { AssistantSseEvent } from '@/components/assistant/sse';

const AI_SOURCE_TYPE = 'http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia';

async function read(firstToken: Record<string, string>): Promise<AssistantSseEvent[]> {
  const body = [firstToken, { text: 'lo' }]
    .map((payload) => `event: token\ndata: ${JSON.stringify(payload)}\n\n`)
    .concat('event: error\ndata: {"code":503,"detail":"gone"}\n\n')
    .join('');
  const events: AssistantSseEvent[] = [];
  for await (const event of readAssistantSseStream(new Response(body).body!)) {
    events.push(event);
  }
  return events;
}

describe('readAssistantSseStream with the source mark on the first token', () => {
  it('yields the same events as without the mark', async () => {
    const marked = await read({ text: 'Hel', digital_source_type: AI_SOURCE_TYPE });

    expect(marked).toEqual(await read({ text: 'Hel' }));
    expect(marked[0]).toEqual({ type: 'token', text: 'Hel' });
  });
});
