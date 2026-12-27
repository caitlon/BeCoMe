// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';

// The e2e run reads certificate files that only `npm run dev:e2e` makes.
vi.mock('node:fs', () => ({ default: { readFileSync: () => 'pem' } }));

/** The two configs as a run with these variables reads them; a variable left out is unset. */
async function loadConfigs(env: Record<string, string> = {}) {
  for (const name of ['CI', 'E2E_PORT', 'E2E_API_PORT', 'E2E_HTTPS']) {
    vi.stubEnv(name, env[name]);
  }
  vi.resetModules();
  const [playwright, vite] = await Promise.all([
    import('../playwright.config'),
    import('../vite.config'),
  ]);
  const server = vite.default.server!;
  return {
    playwright: playwright.default,
    webServer: playwright.default.webServer as { url: string; reuseExistingServer: boolean },
    server,
    proxied: (server.proxy!['/api/v1'] as { target: string }).target,
  };
}

describe('the configs of a local browser run', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('keep the usual ports when the run names none', async () => {
    const { playwright, webServer, server, proxied } = await loadConfigs();

    expect(playwright.use?.baseURL).toBe('https://localhost:8080');
    expect(webServer.url).toBe('https://localhost:8080');
    expect(server.port).toBe(8080);
    expect(proxied).toBe('http://localhost:8000');
  });

  it('serve and ask at the ports the run names', async () => {
    const { playwright, webServer, server, proxied } = await loadConfigs({
      E2E_PORT: '23456',
      E2E_API_PORT: '23457',
    });

    expect(playwright.use?.baseURL).toBe('https://localhost:23456');
    expect(webServer.url).toBe('https://localhost:23456');
    expect(server.port).toBe(23456);
    expect(proxied).toBe('http://localhost:23457');
  });

  it('never test a server that was already there, outside CI either', async () => {
    const { playwright, webServer } = await loadConfigs();

    expect(webServer.reuseExistingServer).toBe(false);
    expect(playwright.globalSetup).toBe('./e2e/global-setup.ts');
  });

  it('hold the e2e server to its port, and no other dev server', async () => {
    expect((await loadConfigs({ E2E_HTTPS: '1' })).server.strictPort).toBe(true);
    expect((await loadConfigs()).server.strictPort).toBe(false);
  });
});
