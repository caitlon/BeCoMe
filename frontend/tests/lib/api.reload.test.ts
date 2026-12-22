import { describe, it, expect, vi, beforeEach, afterEach, type Mock } from 'vitest';
import { api } from '@/lib/api';
import { isReloadHeld } from '@/lib/reload-hold';
import { deferred } from '@tests/support/deferred';

describe('API requests and a reload of the app', () => {
  let answers: Mock<(...args: unknown[]) => Promise<unknown>>;

  beforeEach(() => {
    answers = vi.fn();
    // The client reads the CSRF token off the headers of every response.
    vi.stubGlobal('fetch', async (...args: unknown[]) => ({ headers: new Headers(), ...(await answers(...args)) }));
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const photo = () => new File(['x'], 'photo.jpg', { type: 'image/jpeg' });

  it.each([
    ['a mutation', 'json', () => api.updateProject('p1', { name: 'New' })],
    ['a sign-in', 'json', () => api.login('user@example.com', 'pass')],
    ['a photo upload', 'json', () => api.uploadPhoto(photo())],
    ['a data export', 'json', () => api.exportData()],
    ['a result export', 'blob', () => api.exportProjectResult('p1', 'pdf', 'en', 'light')],
  ] as const)('is held while %s is sent and while its answer is read', async (_name, reader, call) => {
    const answer = deferred<unknown>();
    const body = deferred<unknown>();
    const read = vi.fn(() => body.promise);
    answers.mockReturnValueOnce(answer.promise);
    expect(isReloadHeld()).toBe(false);

    const result = call();
    expect(isReloadHeld()).toBe(true);

    answer.resolve({ ok: true, status: 200, [reader]: read });
    await vi.waitFor(() => expect(read).toHaveBeenCalled());
    expect(isReloadHeld()).toBe(true);

    body.resolve({});
    await result;
    expect(isReloadHeld()).toBe(false);
  });

  it('is free while a page reads its data, which the next load reads again', async () => {
    const answer = deferred<unknown>();
    answers.mockReturnValueOnce(answer.promise);

    const result = api.getProjects();
    expect(isReloadHeld()).toBe(false);

    answer.resolve({ ok: true, status: 200, json: () => Promise.resolve([]) });
    await result;
  });

  it('is held while the session is refreshed, which replaces the cookie of the session', async () => {
    const refresh = deferred<unknown>();
    answers
      .mockResolvedValueOnce({ ok: false, status: 401, json: () => Promise.resolve({}) })
      .mockReturnValueOnce(refresh.promise)
      .mockResolvedValueOnce({ ok: true, status: 200, json: () => Promise.resolve([]) });

    const result = api.getProjects();
    await vi.waitFor(() => expect(answers).toHaveBeenCalledTimes(2));
    expect(isReloadHeld()).toBe(true);

    refresh.resolve({ ok: true, status: 200 });
    await result;
    expect(isReloadHeld()).toBe(false);
  });

  it('waits until the caller of a refused upload has its error', async () => {
    const error = deferred<unknown>();
    answers.mockResolvedValueOnce({ ok: false, status: 413, json: () => error.promise });

    const result = api.uploadPhoto(photo()).catch((reason: Error) => reason);
    await vi.waitFor(() => expect(answers).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve));
    expect(isReloadHeld()).toBe(true);

    error.resolve({ detail: 'Too large' });
    expect(await result).toMatchObject({ status: 413 });
    expect(isReloadHeld()).toBe(false);
  });
});
