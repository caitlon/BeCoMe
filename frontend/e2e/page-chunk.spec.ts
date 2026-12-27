import { test, expect, type Page } from '@playwright/test';
import { BUILT_APP_USER, mockSignIn, startBuiltApp, type BuiltApp } from './built-app';

// One worker for the file, so that each browser builds the app once.
test.describe.configure({ mode: 'default' });

let app: BuiltApp;

// eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from this pattern
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(180_000);
  app = await startBuiltApp();
});

test.afterAll(async () => {
  await app?.close();
});

/** Opens a page of the built app as a signed-out visitor and counts the full loads after it. */
async function openApp(page: Page, path: string, signIn = async () => {}) {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await signIn();
  // Firefox and WebKit can hold the load event back until a chunk that is still on its way arrives.
  await page.goto(`${app.origin}${path}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();

  const loads: string[] = [];
  page.on('request', (request) => {
    if (request.isNavigationRequest()) loads.push(new URL(request.url()).pathname);
  });
  return loads;
}

/** Answers 404 for a chunk, as the server does after a deploy: `times` times, or for good. */
async function removeChunk(page: Page, name: string, times?: number) {
  const requests: string[] = [];
  await page.route(
    new RegExp(`/assets/${name}-[^/]+\\.js$`),
    (route) => {
      requests.push(route.request().url());
      return route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' });
    },
    { times },
  );
  return requests;
}

const errorScreen = (page: Page) => page.getByRole('heading', { name: 'Something went wrong' });

test.describe('A page whose chunk is gone', () => {
  test('is shown after one full load of its address', async ({ page }) => {
    const loads = await openApp(page, '/');
    const missed = await removeChunk(page, 'FAQ', 1);

    await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();

    await expect(page.getByRole('heading', { level: 1, name: 'Frequently Asked Questions' })).toBeVisible();
    await expect(page).toHaveURL(`${app.origin}/faq`);
    expect(missed).toHaveLength(1);
    expect(loads).toEqual(['/faq']);
  });

  test('leaves the error screen after one full load when it stays gone', async ({ page }) => {
    const loads = await openApp(page, '/');
    const missed = await removeChunk(page, 'FAQ');

    await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();

    await expect(errorScreen(page)).toBeVisible();
    expect(missed).toHaveLength(2);
    expect(loads).toEqual(['/faq']);
  });

  test('shows the error screen and loads nothing when the connection is down', async ({ page, context }) => {
    const loads = await openApp(page, '/');
    await context.setOffline(true);

    await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();

    await expect(errorScreen(page)).toBeVisible();
    expect(loads).toEqual([]);
  });
});

test.describe('A navigation while a page is still on its way', () => {
  /** Never answers for a page's chunk, so that leaving aborts its import, and says once it is asked for. */
  async function holdChunk(page: Page, name: string) {
    let onRequest = () => {};
    const asked = new Promise<void>((resolve) => {
      onRequest = resolve;
    });
    await page.route(new RegExp(`/assets/${name}-[^/]+\\.js$`), () => onRequest());
    return { asked };
  }

  /** Goes to the About page by its address, as a person does, from a server that takes its time. */
  async function goElsewhere(page: Page, answerAfter = 1_000) {
    await page.route(`${app.origin}/about`, async (route) => {
      await new Promise((resolve) => setTimeout(resolve, answerAfter));
      await route.continue();
    });
    await page.evaluate(() => globalThis.location.assign('/about'));
  }

  /** What the app says when it takes an import for a chunk that is gone. */
  function complaints(page: Page) {
    const said: string[] = [];
    page.on('console', (message) => {
      if (/React rendering error|chunk is missing/.test(message.text())) said.push(message.text());
    });
    return said;
  }

  const about = (page: Page) => page.getByRole('heading', { level: 1, name: 'About BeCoMe' });

  test('ends on the page the person went to', async ({ page }) => {
    const loads = await openApp(page, '/');
    const faq = await holdChunk(page, 'FAQ');
    const said = complaints(page);
    await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();
    await faq.asked;

    await goElsewhere(page);

    await expect(about(page)).toBeVisible();
    expect(loads).toEqual(['/about']);
    expect(said).toEqual([]);
  });

  test('that the browser gives the page no sign of arrives when it is answered soon', async ({ page }) => {
    await page.addInitScript(() => {
      const listen = globalThis.addEventListener.bind(globalThis);
      globalThis.addEventListener = (type: string, listener: EventListenerOrEventListenerObject) => {
        if (type !== 'beforeunload') listen(type, listener);
      };
      Object.defineProperty(globalThis, 'navigation', { value: undefined });
    });
    const loads = await openApp(page, '/');
    const faq = await holdChunk(page, 'FAQ');
    const said = complaints(page);
    await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();
    await faq.asked;

    await goElsewhere(page, 500);

    await expect(about(page)).toBeVisible();
    expect(loads).toEqual(['/about']);
    expect(said).toEqual([]);
  });

  test('that aborts the first page of the document shows no error screen', async ({ page }) => {
    await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
    const faq = await holdChunk(page, 'FAQ');
    const said = complaints(page);
    await page.goto(`${app.origin}/faq`, { waitUntil: 'domcontentloaded' });
    await faq.asked;

    await goElsewhere(page);

    await expect(about(page)).toBeVisible();
    expect(said).toEqual([]);
  });
});

test.describe("The projects page's chunk", () => {
  const pages = [
    'Landing', 'Login', 'Register', 'ForgotPassword', 'ResetPassword', 'VerifyEmail', 'Projects', 'ProjectDetail',
    'Profile', 'CaseStudies', 'CaseStudy', 'About', 'Documentation', 'FAQ', 'Privacy', 'Terms', 'Onboarding', 'NotFound',
  ];

  test('is asked for while the login form is open, and no other page is', async ({ page }) => {
    const scripts: string[] = [];
    page.on('request', (request) => scripts.push(new URL(request.url()).pathname));
    // Held for the whole test: the form must not wait for it.
    let held = 0;
    await page.route(/\/assets\/Projects-[^/]+\.js$/, () => {
      held += 1;
    });

    await openApp(page, '/login');

    await expect(page.getByPlaceholder('you@example.com')).toBeVisible();
    await expect.poll(() => held).toBe(1);
    const asked = pages.filter((name) => scripts.some((path) => new RegExp(`^/assets/${name}-[^/]+\\.js$`).test(path)));
    expect(asked).toEqual(['Login', 'Projects']);
  });

  test('that failed once ahead shows nothing, and the sign-in still ends on the projects page', async ({ page }) => {
    const missed = await removeChunk(page, 'Projects', 1);
    const loads = await openApp(page, '/login', () => mockSignIn(page));

    await expect.poll(() => missed.length).toBe(1);
    await expect(page.getByRole('heading', { level: 1, name: 'Welcome Back' })).toBeVisible();
    await expect(errorScreen(page)).toBeHidden();
    expect(loads).toEqual([]);

    await page.getByPlaceholder('you@example.com').fill(BUILT_APP_USER.email);
    await page.getByPlaceholder('Enter your password').fill('TestPass123!@#');
    await page.getByRole('button', { name: 'Sign In' }).click();

    await expect(page.getByRole('heading', { level: 1, name: 'Projects' })).toBeVisible();
    await expect(page).toHaveURL(`${app.origin}/projects`);
    await expect(errorScreen(page)).toBeHidden();
    // A browser either asks for the failed chunk again, or keeps the failure until the address is
    // loaded in full, which the router's page then does once.
    expect([[], ['/projects']]).toContainEqual(loads);
  });
});

test.describe('A chunk of the assistant', () => {
  /** Signs the app in, with the assistant switched on. */
  async function openSignedIn(page: Page) {
    const loads = await openApp(page, '/faq', async () => {
      await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: BUILT_APP_USER }));
      await page.route('**/api/v1/assistant/config', (route) =>
        route.fulfill({ json: { enabled: true, mode: 'workflow' } }),
      );
    });
    await expect(page.getByRole('button', { name: /Ada/ })).toBeVisible();
    return loads;
  }
  const goTo = async (page: Page, name: string, heading: string) => {
    await page.getByRole('navigation').getByRole('link', { name }).click();
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
  };
  const button = (page: Page) => page.getByRole('navigation').getByRole('button', { name: 'Assistant' });

  for (const [chunk, name] of [
    ['triggers', 'Assistant buttons'],
    ['AssistantRoot', 'Assistant panel'],
  ]) {
    test(`(${chunk}) that failed once is tried again on the next page`, async ({ page }) => {
      await removeChunk(page, chunk, 1);
      // The next page has to come after the failure, or it would only join the first try.
      const failed = page.waitForEvent('console', (message) => message.text().includes(`${name} failed to load`));
      const loads = await openSignedIn(page);
      await failed;
      await expect(button(page)).toBeHidden();

      await goTo(page, 'About', 'About BeCoMe');

      await expect(button(page)).toBeVisible();
      expect(loads).toEqual([]);
    });
  }

  test('is not asked for by a visitor who has not signed in', async ({ page }) => {
    const scripts: string[] = [];
    page.on('request', (request) => scripts.push(new URL(request.url()).pathname));

    await openApp(page, '/');
    await page.waitForLoadState('networkidle');

    expect(scripts.filter((path) => /^\/assets\/(AssistantRoot|triggers)-/.test(path))).toEqual([]);
    expect(scripts.some((path) => /^\/assets\/Landing-/.test(path))).toBe(true);
  });

  test('that is gone leaves the pages alone, loads nothing and is reported once', async ({ page }) => {
    // Held back until the first page is on screen: before that no failure reloads anything.
    let pageShown = () => {};
    const shown = new Promise<void>((resolve) => {
      pageShown = resolve;
    });
    let missed = 0;
    await page.route(/\/assets\/triggers-[^/]+\.js$/, async (route) => {
      await shown;
      missed += 1;
      await route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' });
    });
    const reports: string[] = [];
    page.on('console', (message) => {
      if (message.text().includes('Assistant buttons failed to load')) reports.push(message.text());
    });
    const loads = await openSignedIn(page);

    pageShown();
    await expect.poll(() => reports.length).toBe(1);
    await goTo(page, 'About', 'About BeCoMe');
    await expect.poll(() => missed).toBe(2);
    await goTo(page, 'FAQ', 'Frequently Asked Questions');
    await expect.poll(() => missed).toBe(3);

    await expect(page.getByRole('heading', { level: 1, name: 'Frequently Asked Questions' })).toBeVisible();
    await expect(button(page)).toBeHidden();
    await expect(errorScreen(page)).toBeHidden();
    expect(reports).toHaveLength(1);
    expect(loads).toEqual([]);
  });
});
