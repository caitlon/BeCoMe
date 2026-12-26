import { execFile } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import type { Page, Request } from '@playwright/test';
import { preview, type Plugin } from 'vite';

const FRONTEND = path.resolve(import.meta.dirname, '..');

export interface BuiltApp {
  readonly origin: string;
  /** The folder of the built files. */
  readonly dist: string;
  readonly close: () => Promise<void>;
}

/**
 * Builds the app into a temporary folder and serves it on a free port.
 *
 * The other specs run against the dev server, which has no chunks: only a build gives every
 * page a file of its own with a hash in its name. The build includes the assistant, as the
 * deployed ones do. Unless `prerendered` is set, every address gets the empty shell; with it the
 * public pages are the HTML that the deployed build serves, and it takes twice as long to make.
 * With a sitekey the forms draw the bot check, and the spec has to answer for Cloudflare's script.
 * With a DSN the app reports its errors, and the spec has to answer for the tracker's address.
 */
export async function startBuiltApp({
  turnstileSiteKey = '',
  sentryDsn = '',
  prerendered = false,
} = {}): Promise<BuiltApp> {
  // The renderer imports its packages by name, so its build has to sit inside the project.
  const parent = prerendered ? path.join(FRONTEND, 'node_modules') : tmpdir();
  const outDir = await mkdtemp(path.join(parent, prerendered ? '.become-built-app-' : 'become-built-app-'));
  try {
    return await buildAndServe(outDir, turnstileSiteKey, sentryDsn, prerendered);
  } catch (error) {
    await rm(outDir, { recursive: true, force: true });
    throw error;
  }
}

const SHELL_ROUTES = /^\/(login|register|forgot-password|reset-password|verify-email|projects(\/[^/]+)?|profile|onboarding)\/?$/;

/** The first of the two languages in the browser's list, which is in the order of its preference. */
const readsCzech = (list = '') => /^(?:(?!(?:cs|en)\b)[^,]*,\s*)*cs(?:[-;,]|$)/i.test(list);

/**
 * Gives a public address its own page in the reader's language, a page behind a login the empty shell and any other address
 * the 404 page (with status 200), as nginx.conf does. Vite's preview would answer all of them with
 * the landing page, which the app does not hydrate elsewhere.
 */
function pagesAsNginxServesThem(dist: string): Plugin {
  return {
    name: 'pages-as-nginx-serves-them',
    configurePreviewServer(server) {
      server.middlewares.use((request, _response, next) => {
        const { pathname } = new URL(request.url ?? '/', 'http://localhost');
        if (path.extname(pathname) === '') {
          const chosen = /(?:^|;\s*)become_language=(cs|en)(?:;|$)/.exec(request.headers.cookie ?? '')?.[1];
          const czech = chosen ? chosen === 'cs' : readsCzech(request.headers['accept-language']);
          const file = czech ? 'index.cs.html' : 'index.html';
          const page = path.posix.join(pathname, file);
          const fallback = SHELL_ROUTES.test(pathname) ? '/spa.html' : '/404.html';
          request.url = existsSync(path.join(dist, page)) ? page : fallback;
        }
        next();
      });
    },
  };
}

async function buildAndServe(
  outDir: string,
  turnstileSiteKey: string,
  sentryDsn: string,
  prerendered: boolean,
): Promise<BuiltApp> {
  const dist = path.join(outDir, 'dist');
  const run = (script: string, ...args: string[]) =>
    promisify(execFile)(process.execPath, [path.join(FRONTEND, script), ...args], {
      cwd: FRONTEND,
      env: {
        ...process.env,
        // Playwright's own NODE_ENV would put the development build of React into the bundle.
        NODE_ENV: 'production',
        VITE_ASSISTANT_ENABLED: 'true',
        // Empty, so that a developer's own env file cannot point the test at a live service.
        VITE_API_URL: '',
        VITE_SENTRY_DSN: sentryDsn,
        VITE_TURNSTILE_SITE_KEY: turnstileSiteKey,
      },
    });
  // Vite refuses a second build of a project while one runs. The workers of other browsers build
  // at the same time, each into a folder of its own.
  const build = (...args: string[]) => run('node_modules/vite/bin/vite.js', 'build', '--bypass-lock', ...args);

  await build('--outDir', dist);
  if (prerendered) {
    const renderer = path.join(outDir, 'dist-ssr');
    await build('--ssr', 'src/entry-server.tsx', '--outDir', renderer);
    await run('scripts/prerender.mjs', dist, renderer);
  }
  const server = await preview({
    root: FRONTEND,
    logLevel: 'warn',
    build: { outDir: dist },
    preview: { host: 'localhost', port: 0 },
    plugins: prerendered ? [pagesAsNginxServesThem(dist)] : [],
  });
  const address = server.httpServer.address();
  if (address === null || typeof address === 'string') throw new Error('The preview server has no port');

  return {
    origin: `http://localhost:${address.port}`,
    dist,
    close: async () => {
      await server.close();
      await rm(outDir, { recursive: true, force: true });
    },
  };
}

export const BUILT_APP_USER = { id: 'u1', email: 'ada@example.com', first_name: 'Ada', last_name: '', photo_url: null };

/**
 * Answers for the API to a visitor who signs in on the login form: the session probe is refused
 * until the sign-in, the projects page is empty and the assistant is off. `onLogin` gets every
 * sign-in request.
 */
export async function mockSignIn(page: Page, onLogin?: (request: Request) => void) {
  let signedIn = false;
  await page.route('**/api/v1/auth/me', (route) =>
    signedIn
      ? route.fulfill({ json: BUILT_APP_USER })
      : route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  await page.route('**/api/v1/auth/login', (route) => {
    onLogin?.(route.request());
    signedIn = true;
    return route.fulfill({ json: { access_token: 'token', token_type: 'bearer', user: BUILT_APP_USER } });
  });
  await page.route('**/api/v1/projects?*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/invitations', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/assistant/config', (route) =>
    route.fulfill({ json: { enabled: false, mode: 'workflow' } }),
  );
}
