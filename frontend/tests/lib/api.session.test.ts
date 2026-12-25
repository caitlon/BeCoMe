import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferred, type Deferred } from '@tests/support/deferred';
import { FakeLockManager } from '@tests/support/fake-lock-manager';

type Api = typeof import('@/lib/api').api;

interface SentRequest {
  readonly path: string;
  readonly method: string;
  readonly csrf: string | undefined;
  readonly answer: Deferred<Response>;
}

/** An answer of the API, with the CSRF token of the session it speaks for when there is one. */
function answerOf(status: number, token?: string): Response {
  return new Response(JSON.stringify(status < 400 ? [] : { detail: 'Refused' }), {
    status,
    headers: token ? { 'X-CSRF-Token': token } : {},
  });
}

describe('An answer that arrives after the session has changed', () => {
  let api: Api;
  let expired: ReturnType<typeof vi.fn<() => void>>;
  let sent: SentRequest[];

  beforeEach(async () => {
    sent = [];
    vi.stubGlobal('fetch', (input: string, init: RequestInit = {}) => {
      const answer = deferred<Response>();
      sent.push({
        path: input.replace(/^.*\/api\/v1/, '').replace(/\?.*$/, ''),
        method: init.method ?? 'GET',
        csrf: (init.headers as Record<string, string> | undefined)?.['X-CSRF-Token'],
        answer,
      });
      return answer.promise;
    });
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.resetModules();
    ({ api } = await import('@/lib/api'));
    expired = vi.fn<() => void>();
    api.setOnSessionExpired(expired);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  /** The newest request to a path, once the client has sent `count` of them. */
  async function request(path: string, count = 1): Promise<SentRequest> {
    await vi.waitFor(() => expect(sent.filter((one) => one.path === path)).toHaveLength(count));
    return sent.filter((one) => one.path === path)[count - 1];
  }

  async function signIn(token: string, count = 1): Promise<void> {
    const login = api.login('b@example.com', 'pass');
    (await request('/auth/login', count)).answer.resolve(answerOf(200, token));
    await login;
  }

  async function signOut(): Promise<void> {
    const logout = api.logout();
    (await request('/auth/logout')).answer.resolve(new Response(null, { status: 204 }));
    await logout;
  }

  /** The CSRF token the next write of the tab goes out with. */
  async function tokenOfNextWrite(): Promise<string | undefined> {
    const write = api.deleteProject('next');
    const { csrf, answer } = await request('/projects/next');
    answer.resolve(new Response(null, { status: 204 }));
    await write;
    return csrf;
  }

  it('leaves the CSRF token of a sign-in alone', async () => {
    const probe = api.getCurrentUser(true);
    const old = await request('/auth/me');
    await signIn('token-b');

    old.answer.resolve(answerOf(200, 'token-a'));
    await probe;

    expect(await tokenOfNextWrite()).toBe('token-b');
  });

  it('brings no CSRF token back after a sign-out', async () => {
    const probe = api.getCurrentUser(true);
    const old = await request('/auth/me');
    await signOut();

    old.answer.resolve(answerOf(200, 'token-a'));
    await probe;

    expect(await tokenOfNextWrite()).toBeUndefined();
  });

  it('leaves the CSRF token alone after a sign-in in another tab', async () => {
    const oldProbe = api.getCurrentUser(true);
    const old = await request('/auth/me');
    api.sessionChanged();
    const newProbe = api.getCurrentUser(true);
    (await request('/auth/me', 2)).answer.resolve(answerOf(200, 'token-b'));
    await newProbe;

    old.answer.resolve(answerOf(200, 'token-a'));
    await oldProbe;

    expect(await tokenOfNextWrite()).toBe('token-b');
  });

  it('keeps sending the old CSRF token until the session of another tab has brought its own', async () => {
    document.cookie = '__Host-csrf_token=token-b; Path=/; Secure';
    await signIn('token-a');

    api.sessionChanged();

    expect(await tokenOfNextWrite()).toBe('token-a');
    document.cookie = '__Host-csrf_token=; Path=/; Secure; Max-Age=0';
  });

  const photo = () => new File(['x'], 'photo.jpg', { type: 'image/jpeg' });

  const calls: ReadonlyArray<[string, string, () => Promise<unknown>]> = [
    ['a write', '/users/me', () => api.updateCurrentUser({ first_name: 'A' })],
    ['a read', '/projects', () => api.getProjects()],
    ['a photo upload', '/users/me/photo', () => api.uploadPhoto(photo())],
    ['a result export', '/projects/p1/result/export', () => api.exportProjectResult('p1', 'csv', 'en', 'light')],
    ['a question to the assistant', '/assistant/chat/stream', () => api.requestStream('/assistant/chat/stream', { method: 'POST' })],
  ];

  it.each(calls)('does not send %s again for the new account when it was refused', async (_name, path, call) => {
    const outcome = expect(call()).rejects.toMatchObject({ status: 401 });
    const old = await request(path);
    await signIn('token-b');

    old.answer.resolve(answerOf(401));
    await outcome;

    expect(sent.map((one) => one.path)).toEqual([path, '/auth/login']);
    expect(expired).not.toHaveBeenCalled();
  });

  it.each(calls)('does not send %s again when the sign-in came during its refresh', async (_name, path, call) => {
    const outcome = expect(call()).rejects.toMatchObject({ status: 401 });
    (await request(path)).answer.resolve(answerOf(401));
    const refresh = await request('/auth/refresh');
    await signIn('token-b');

    refresh.answer.resolve(answerOf(200, 'token-a'));
    await outcome;

    expect(sent.map((one) => one.path)).toEqual([path, '/auth/refresh', '/auth/login']);
    expect(await tokenOfNextWrite()).toBe('token-b');
  });

  it.each(calls)('gives no expiry signal when the refresh for %s is refused late', async (_name, path, call) => {
    const outcome = expect(call()).rejects.toMatchObject({ status: 401 });
    (await request(path)).answer.resolve(answerOf(401));
    const refresh = await request('/auth/refresh');
    await signIn('token-b');

    refresh.answer.resolve(answerOf(401));
    await outcome;

    expect(expired).not.toHaveBeenCalled();
  });

  // A caller retries a request on "unavailable", and would send it with the new cookies.
  it.each(calls)('says 401, not "unavailable", when the refresh for %s breaks down late', async (_name, path, call) => {
    const outcome = expect(call()).rejects.toMatchObject({ status: 401 });
    (await request(path)).answer.resolve(answerOf(401));
    const refresh = await request('/auth/refresh');
    await signIn('token-b');

    refresh.answer.resolve(answerOf(503));
    await outcome;

    expect(expired).not.toHaveBeenCalled();
  });

  it('leaves the CSRF token alone when it is the look at the session after a wait for another tab', async () => {
    const locks = new FakeLockManager();
    const asked = vi.spyOn(locks, 'request');
    vi.stubGlobal('navigator', { locks });
    const otherTab = deferred<void>();
    void locks.request('become-session-refresh', {}, () => otherTab.promise);
    const outcome = expect(api.getProjects()).rejects.toMatchObject({ status: 401 });
    (await request('/projects')).answer.resolve(answerOf(401));
    // The other tab's request, one that takes only a free lock, and the one that waits.
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(3));
    otherTab.resolve();
    const look = await request('/auth/me');
    await signIn('token-b');

    look.answer.resolve(answerOf(200, 'token-a'));
    await outcome;

    expect(await tokenOfNextWrite()).toBe('token-b');
  });

  it('does not decide over a request of the new session, which gets a refresh of its own', async () => {
    const oldRead = expect(api.getProjects()).rejects.toMatchObject({ status: 401 });
    (await request('/projects')).answer.resolve(answerOf(401));
    const oldRefresh = await request('/auth/refresh');
    await signIn('token-b');

    const newRead = api.getInvitations();
    (await request('/invitations')).answer.resolve(answerOf(401));
    const newRefresh = await request('/auth/refresh', 2);
    oldRefresh.answer.resolve(answerOf(401));
    await oldRead;
    // A second request of the new session still joins the refresh that is out.
    const newWrite = api.deleteProject('p1');
    (await request('/projects/p1')).answer.resolve(answerOf(401));
    newRefresh.answer.resolve(answerOf(200, 'token-b2'));

    (await request('/invitations', 2)).answer.resolve(answerOf(200));
    const retried = await request('/projects/p1', 2);
    retried.answer.resolve(new Response(null, { status: 204 }));
    await Promise.all([newRead, newWrite]);
    expect(retried.csrf).toBe('token-b2');
    expect(sent.filter((one) => one.path === '/auth/refresh')).toHaveLength(2);
    expect(expired).not.toHaveBeenCalled();
  });

  it.each([
    ['a read', '/invitations', () => api.getInvitations()],
    ['a result export', '/projects/p1/result/export', () => api.exportProjectResult('p1', 'csv', 'en', 'light')],
  ] as const)('does not re-arm the expiry signal of the new session with %s', async (_name, path, call) => {
    const late = call();
    const old = await request(path);
    await signIn('token-b');
    const firstLoss = expect(api.getProjects()).rejects.toMatchObject({ status: 401 });
    (await request('/projects')).answer.resolve(answerOf(401));
    (await request('/auth/refresh')).answer.resolve(answerOf(401));
    await firstLoss;
    expect(expired).toHaveBeenCalledTimes(1);

    old.answer.resolve(answerOf(200));
    await late;
    const secondLoss = expect(api.getProjects()).rejects.toMatchObject({ status: 401 });
    (await request('/projects', 2)).answer.resolve(answerOf(401));
    (await request('/auth/refresh', 2)).answer.resolve(answerOf(401));
    await secondLoss;

    expect(expired).toHaveBeenCalledTimes(1);
  });
});
