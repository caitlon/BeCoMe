import { execFile } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import { preview } from 'vite';

const FRONTEND = path.resolve(import.meta.dirname, '..');

export interface BuiltApp {
  readonly origin: string;
  readonly close: () => Promise<void>;
}

/**
 * Builds the app into a temporary folder and serves it on a free port.
 *
 * The other specs run against the dev server, which has no chunks: only a build gives every
 * page a file of its own with a hash in its name. The build includes the assistant, as the
 * deployed ones do. It has no prerendered pages, so every address gets the empty shell.
 * With a sitekey the forms draw the bot check, and the spec has to answer for Cloudflare's script.
 */
export async function startBuiltApp({ turnstileSiteKey = '' } = {}): Promise<BuiltApp> {
  const outDir = await mkdtemp(path.join(tmpdir(), 'become-built-app-'));
  try {
    return await buildAndServe(outDir, turnstileSiteKey);
  } catch (error) {
    await rm(outDir, { recursive: true, force: true });
    throw error;
  }
}

async function buildAndServe(outDir: string, turnstileSiteKey: string): Promise<BuiltApp> {
  await promisify(execFile)(
    process.execPath,
    // Vite refuses a second build of a project while one runs. The workers of other browsers build
    // at the same time, each into a folder of its own.
    [path.join(FRONTEND, 'node_modules/vite/bin/vite.js'), 'build', '--outDir', outDir, '--bypass-lock'],
    {
      cwd: FRONTEND,
      env: {
        ...process.env,
        // Playwright's own NODE_ENV would put the development build of React into the bundle.
        NODE_ENV: 'production',
        VITE_ASSISTANT_ENABLED: 'true',
        // Empty, so that a developer's own env file cannot point the test at a live service.
        VITE_API_URL: '',
        VITE_SENTRY_DSN: '',
        VITE_TURNSTILE_SITE_KEY: turnstileSiteKey,
      },
    },
  );
  const server = await preview({
    root: FRONTEND,
    logLevel: 'warn',
    build: { outDir },
    preview: { host: 'localhost', port: 0 },
  });
  const address = server.httpServer.address();
  if (address === null || typeof address === 'string') throw new Error('The preview server has no port');

  return {
    origin: `http://localhost:${address.port}`,
    close: async () => {
      await server.close();
      await rm(outDir, { recursive: true, force: true });
    },
  };
}
