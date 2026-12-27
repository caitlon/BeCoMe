// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { refuseForeignApi } from '../e2e/global-setup';

const API = 'http://localhost:8000/';

/** What Node's fetch rejects with when the connection fails: the reason is in the cause. */
function fetchFailed(code: string) {
  return Object.assign(new TypeError('fetch failed'), { cause: { code } });
}

/** An API that answers, or the way the request to it fails. */
function stubApi(failure?: Error) {
  const fetch = vi.fn(() =>
    failure ? Promise.reject(failure) : Promise.resolve(new Response('ok')),
  );
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

describe('the check before a local browser run', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('refuses an API that this run did not start', async () => {
    const fetch = stubApi();

    await expect(refuseForeignApi({})).rejects.toThrow(
      /did not start[\s\S]*e2e-local\.sh playwright[\s\S]*E2E_API_PORT=8000/,
    );
    expect(fetch).toHaveBeenCalledWith(API, expect.anything());
  });

  it('lets a run go on when the connection is refused, for the specs that mock the API', async () => {
    stubApi(fetchFailed('ECONNREFUSED'));

    await expect(refuseForeignApi({})).resolves.toBeUndefined();
  });

  it.each([
    ['is too busy to answer in time', new DOMException('timed out', 'TimeoutError')],
    ['drops the connection', fetchFailed('ECONNRESET')],
  ])('refuses an API that %s', async (_, failure) => {
    stubApi(failure);

    await expect(refuseForeignApi({})).rejects.toThrow('did not start');
  });

  it.each([{ CI: 'true' }, { E2E_API_PORT: '8000' }])('asks nothing with %o', async (env) => {
    const fetch = stubApi();

    await expect(refuseForeignApi(env)).resolves.toBeUndefined();
    expect(fetch).not.toHaveBeenCalled();
  });
});
