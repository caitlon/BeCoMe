import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createUser } from '@tests/factories/user';
import { openAssistantTabs, reached, renderApp } from '@tests/support/assistant-tab';
import { deferred } from '@tests/support/deferred';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';
import { framerMotionMock } from '@tests/utils';

// The real App, router and AuthProvider around stand-ins for the landing page, the transport and
// the panel. The other tab, where a project was left or deleted, is a bare channel on the same
// fake bus.
const transport = vi.hoisted(() => ({ getCurrentUser: vi.fn(), setOnSessionExpired: vi.fn() }));
vi.mock('@/lib/api', () => ({ api: transport }));
vi.mock('framer-motion', () => framerMotionMock);
vi.mock('@/components/assistant/useAssistantConfig', () => ({
  useAssistantConfig: () => ({ isSuccess: true, data: { enabled: true, mode: 'chat' } }),
}));

const PROJECT = '3f2a9c1e-7b4d-4e8a-9c2f-1a5b6d7e8f90';
const OWN = `assistant-chat:v1:user-a:${PROJECT}`;
const GENERAL = 'assistant-chat:v1:user-a:general';
const OTHER_PROJECT = 'assistant-chat:v1:user-a:0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e';
const OTHER_USER = `assistant-chat:v1:user-b:${PROJECT}`;
const UNRELATED = 'unrelated';
const ALL_KEYS = [OWN, GENERAL, OTHER_PROJECT, OTHER_USER, UNRELATED];
const LEFT = { type: 'project-left', projectId: PROJECT };

// Stored after the sign-in, which removes the conversations of every other account.
function seedConversations() {
  ALL_KEYS.forEach((key) => window.sessionStorage.setItem(key, '[]'));
}

const storedKeys = () => ALL_KEYS.filter((key) => window.sessionStorage.getItem(key) !== null);
// What is left once every conversation of the project is gone, whoever it belongs to.
const KEPT = [GENERAL, OTHER_PROJECT, UNRELATED];

describe('a project left or deleted in another tab', () => {
  let tabs: ReturnType<typeof openAssistantTabs>;

  async function fromTheOtherTab(message: unknown) {
    await act(async () => tabs.otherTab.postMessage(message));
  }

  beforeEach(() => {
    tabs = openAssistantTabs('become-assistant');
    transport.getCurrentUser.mockReset().mockResolvedValue(createUser({ id: 'user-a' }));
    transport.setOnSessionExpired.mockReset();
  });

  afterEach(() => {
    tabs.close();
  });

  it.each(['is on screen', 'threw', 'did not load'] as const)(
    'has its conversation erased, when the panel %s',
    async (state) => {
      await renderApp(state);
      await waitFor(() => expect(reached(state)).toBeGreaterThan(0));
      seedConversations();

      await fromTheOtherTab(LEFT);

      expect(storedKeys()).toEqual(KEPT);
      // This tab only heard about it: it has one channel open and told nobody.
      expect(FakeBroadcastChannel.openCount('become-assistant')).toBe(2);
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
    }
  );

  it.each([
    { message: 'no project id', data: { type: 'project-left' } },
    { message: 'the word general', data: { type: 'project-left', projectId: 'general' } },
    { message: 'a number', data: { type: 'project-left', projectId: 7 } },
    { message: 'a list holding the id', data: { type: 'project-left', projectId: [PROJECT] } },
    { message: 'an id with more text', data: { type: 'project-left', projectId: `${PROJECT}:x` } },
    { message: 'an unknown type', data: { type: 'project-kept', projectId: PROJECT } },
    { message: 'null', data: null },
    { message: 'a string', data: 'project-left' },
  ])('changes nothing for a message with $message', async ({ data }) => {
    await renderApp('is on screen');
    seedConversations();

    await fromTheOtherTab(data);

    expect(storedKeys()).toEqual(ALL_KEYS);
    // The tab was listening: a message in the right form still reaches it.
    await fromTheOtherTab(LEFT);
    expect(storedKeys()).not.toContain(OWN);
  });

  it('has its conversation erased with nobody signed in', async () => {
    const { UnauthorizedError } = await import('@/lib/errors');
    transport.getCurrentUser.mockRejectedValue(new UnauthorizedError());
    await renderApp('is on screen', 'unauthenticated: nobody');
    seedConversations();

    await fromTheOtherTab(LEFT);

    expect(storedKeys()).toEqual(KEPT);
    expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
  });

  // The tab holds nobody yet, and the message does not come a second time.
  it('has its conversation erased while the first session check is still out', async () => {
    const check = deferred<ReturnType<typeof createUser>>();
    transport.getCurrentUser.mockReturnValue(check.promise);
    await renderApp('is on screen', 'loading: nobody');
    seedConversations();

    await fromTheOtherTab(LEFT);
    expect(storedKeys()).toEqual(KEPT);
    await act(async () => check.resolve(createUser({ id: 'user-a' })));

    await screen.findByText('authenticated: user-a');
    expect(storedKeys()).toEqual(KEPT);
  });

  it('has its conversation erased after a session check that could not reach the server', async () => {
    const { NetworkError } = await import('@/lib/errors');
    transport.getCurrentUser.mockRejectedValue(new NetworkError());
    await renderApp('is on screen', 'serviceUnavailable: nobody');
    seedConversations();

    await fromTheOtherTab(LEFT);
    expect(storedKeys()).toEqual(KEPT);
    transport.getCurrentUser.mockResolvedValue(createUser({ id: 'user-a' }));
    await userEvent.click(screen.getByRole('button', { name: 'check again' }));

    await screen.findByText('authenticated: user-a');
    expect(storedKeys()).toEqual(KEPT);
  });
});
