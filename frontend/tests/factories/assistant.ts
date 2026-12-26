import type { AssistantChatResponse } from '@/types/api';

/**
 * Creates a mock answer of the assistant, with no sources and every check passed.
 */
export function createAssistantResponse(
  overrides: Partial<AssistantChatResponse> = {}
): AssistantChatResponse {
  return {
    answer: 'The best compromise is the midpoint.',
    sources: [],
    tools_used: [],
    checks: { citations_valid: true, numbers_grounded: true, ungrounded_numbers: [] },
    usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, llm_calls: 1, complete: true },
    timing: { ttft_ms: 1, total_ms: 2 },
    ...overrides,
  };
}
