import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FakeLockManager } from '@tests/support/fake-lock-manager';

type Api = typeof import('@/lib/api').api;

/** A client of its own, as every tab has one. The tabs share the cookies and the locks. */
async function openTab(): Promise<{ api: Api; expired: ReturnType<typeof vi.fn> }> {
  vi.resetModules();
  const { api } = await import('@/lib/api');
  const expired = vi.fn();
  api.setOnSessionExpired(expired);
  return { api, expired };
}

/** The API as far as a session goes: a refresh token works once, and a second use ends it. */
class SessionServer {
  accessValid = false;
  revoked = false;
  refreshCookie = 1;
  currentRefresh = 1;
  readonly calls: string[] = [];
  readonly refreshInits: RequestInit[] = [];

  readonly fetch = async (input: string, init: RequestInit = {}): Promise<Response> => {
    const path = input.replace(/^.*\/api\/v1/, '');
    this.calls.push(path);
    const presented = this.refreshCookie;
    await new Promise((resolve) => setTimeout(resolve, 5));
    if (path !== '/auth/refresh') return this.answer(this.accessValid);
    this.refreshInits.push(init);
    if (this.revoked || presented !== this.currentRefresh) {
      this.revoked = true;
      this.accessValid = false;
      return this.answer(false);
    }
    this.currentRefresh += 1;
    this.refreshCookie = this.currentRefresh;
    this.accessValid = true;
    return this.answer(true);
  };

  count(path: string): number {
    return this.calls.filter((call) => call === path).length;
  }

  private answer(ok: boolean): Response {
    return new Response(JSON.stringify(ok ? [] : { detail: 'Unauthorized' }), {
      status: ok ? 200 : 401,
    });
  }
}

describe('Two tabs over one expired session', () => {
  let server: SessionServer;

  beforeEach(() => {
    server = new SessionServer();
    vi.stubGlobal('fetch', server.fetch);
    vi.stubGlobal('navigator', { locks: new FakeLockManager() });
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('send one refresh and both get their answers', async () => {
    const [one, two] = [await openTab(), await openTab()];

    const results = await Promise.all([
      one.api.getProjects(),
      two.api.getProjects(),
      two.api.getInvitations(),
    ]);

    expect(results).toEqual([[], [], []]);
    expect(server.count('/auth/refresh')).toBe(1);
    expect(server.revoked).toBe(false);
    expect(one.expired).not.toHaveBeenCalled();
    expect(two.expired).not.toHaveBeenCalled();
  });

  it('send a refresh that a closed or reloaded page does not cancel', async () => {
    const { api } = await openTab();

    await api.getProjects();

    expect(server.refreshInits).toMatchObject([{ method: 'POST', keepalive: true }]);
  });

  it('refresh one after the other when the first refresh did not get through', async () => {
    const [one, two] = [await openTab(), await openTab()];
    const answer = server.fetch;
    let failed = false;
    vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
      if (failed || !input.endsWith('/auth/refresh')) return answer(input, init);
      failed = true;
      await new Promise((resolve) => setTimeout(resolve, 20));
      throw new TypeError('Failed to fetch');
    });

    const [first, second] = await Promise.allSettled([one.api.getProjects(), two.api.getProjects()]);

    expect(first.status).toBe('rejected');
    expect(second.status).toBe('fulfilled');
    expect(server.count('/auth/me')).toBe(1);
    expect(server.count('/auth/refresh')).toBe(1);
    expect(one.expired).not.toHaveBeenCalled();
  });

  it('are both signed out when the refresh token was used before', async () => {
    server.refreshCookie = 0;
    const [one, two] = [await openTab(), await openTab()];

    const results = await Promise.allSettled([one.api.getProjects(), two.api.getProjects()]);

    expect(results.map((result) => result.status)).toEqual(['rejected', 'rejected']);
    expect(server.revoked).toBe(true);
    expect(one.expired).toHaveBeenCalledTimes(1);
    expect(two.expired).toHaveBeenCalledTimes(1);
  });

  it('do not end the session of the other when the look at the session cannot get through', async () => {
    const [one, two] = [await openTab(), await openTab()];
    const answer = server.fetch;
    vi.stubGlobal('fetch', (input: string, init?: RequestInit) =>
      input.endsWith('/auth/me') ? Promise.reject(new TypeError('Failed to fetch')) : answer(input, init)
    );

    const [first, second] = await Promise.allSettled([one.api.getProjects(), two.api.getProjects()]);

    expect(first.status).toBe('fulfilled');
    expect(second).toMatchObject({ status: 'rejected', reason: { name: 'NetworkError' } });
    expect(server.count('/auth/refresh')).toBe(1);
    expect(two.expired).not.toHaveBeenCalled();
  });
});
