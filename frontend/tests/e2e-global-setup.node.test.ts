// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { refuseForeignApi } from '../e2e/global-setup';

const API = 'http://localhost:8000/';

/** An API that answers, or a port nothing listens on. */
function stubApi(answers: boolean) {
  const fetch = vi.fn(() =>
    answers ? Promise.resolve(new Response('ok')) : Promise.reject(new TypeError('fetch failed')),
  );
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

describe('the check before a local browser run', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('refuses an API that this run did not start', async () => {
    const fetch = stubApi(true);

    await expect(refuseForeignApi({})).rejects.toThrow(
      /did not start[\s\S]*e2e-local\.sh playwright[\s\S]*E2E_API_PORT=8000/,
    );
    expect(fetch).toHaveBeenCalledWith(API, expect.anything());
  });

  it('lets a run go on when nothing answers, for the specs that mock the API', async () => {
    stubApi(false);

    await expect(refuseForeignApi({})).resolves.toBeUndefined();
  });

  it.each([{ CI: 'true' }, { E2E_API_PORT: '8000' }])('asks nothing with %o', async (env) => {
    const fetch = stubApi(true);

    await expect(refuseForeignApi(env)).resolves.toBeUndefined();
    expect(fetch).not.toHaveBeenCalled();
  });
});
