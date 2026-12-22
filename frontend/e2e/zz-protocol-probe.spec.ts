import { spawn, type ChildProcess } from 'node:child_process';
import { firefox, type Browser } from '@playwright/test';
import { test, expect } from './fixtures/base';

const LOADS = 50;
const SERVERS = { h2: 8081, h1: 8082 } as const;
type Protocol = keyof typeof SERVERS;

test.describe.configure({ retries: 0, timeout: 900_000 });

// A second dev server per protocol and worker, apart only in what it answers to ALPN.
const script = (port: number, wanted: string) => `
  import { createServer } from 'vite';
  const server = await createServer({
    cacheDir: 'node_modules/.vite-probe-${port}',
    server: { port: ${port}, strictPort: true, https: { ALPNCallback: ({ protocols }) => protocols.find((name) => name === '${wanted}') ?? 'http/1.1' } },
  });
  await server.listen();
  console.log('ready');
`;

// Firefox on every shard, whatever its own browser is: the loss is rare and takes many loads.
let browser: Browser;
const servers: ChildProcess[] = [];
const portOf = (protocol: Protocol) => SERVERS[protocol] + 10 * test.info().parallelIndex;

test.beforeAll(async ({ browserName }) => {
  test.skip(browserName === 'chromium', 'chromium has one shard and runs the other copy');
  browser = await firefox.launch();
  for (const [protocol, wanted] of [['h2', 'h2'], ['h1', 'http/1.1']] as const) {
    const child = spawn('node', ['--input-type=module', '-e', script(portOf(protocol), wanted)], {
      env: { ...process.env, E2E_HTTPS: '1' },
    });
    servers.push(child);
    await new Promise<void>((resolve, reject) => {
      child.stdout.on('data', (text) => String(text).includes('ready') && resolve());
      child.on('exit', (code) => reject(new Error(`the ${protocol} server ended with ${code}`)));
    });
  }
});

test.afterAll(async () => {
  await browser?.close();
  for (const child of servers.splice(0)) child.kill();
});

for (let part = 0; part < 12; part++) {
  test(`probe protocol ${part}`, async ({ browserName }) => {
    const blank: Record<Protocol, number> = { h2: 0, h1: 0 };
    const spoken: Record<Protocol, string> = { h2: '', h1: '' };
    for (let load = 0; load < LOADS; load++) {
      for (const protocol of load % 2 ? (['h1', 'h2'] as const) : (['h2', 'h1'] as const)) {
        const context = await browser.newContext({ ignoreHTTPSErrors: true });
        const page = await context.newPage();
        const failed: string[] = [];
        page.on('requestfailed', (r) => failed.push(`${new URL(r.url()).pathname} ${r.failure()?.errorText}`));
        page.on('response', (r) => {
          if (r.status() >= 400 && !r.url().includes('/api/')) failed.push(`${new URL(r.url()).pathname} ${r.status()}`);
        });
        await page.goto(`https://localhost:${portOf(protocol)}/register`);
        const shown = await expect(page.getByPlaceholder('you@example.com'))
          .toBeVisible({ timeout: 10_000 })
          .then(() => true, () => false);
        spoken[protocol] ||= await page.evaluate(
          () => (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming).nextHopProtocol,
        );
        if (!shown) {
          blank[protocol] += 1;
          console.log(`PROBE ${JSON.stringify({ name: 'protocol round', project: browserName, protocol, failed })}`);
        }
        await context.close();
      }
    }
    console.log(`PROBE ${JSON.stringify({ name: 'protocol', project: browserName, part, loads: LOADS, spoken, blank })}`);
    expect(spoken).toEqual({ h2: 'h2', h1: 'http/1.1' });
    expect(blank.h1).toBe(0);
  });
}
