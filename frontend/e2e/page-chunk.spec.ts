import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';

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

test.describe('A chunk of the assistant', () => {
  /** Signs the app in, with the assistant switched on. */
  async function openSignedIn(page: Page) {
    const loads = await openApp(page, '/faq', async () => {
      await page.route('**/api/v1/auth/me', (route) =>
        route.fulfill({ json: { id: 'u1', email: 'ada@example.com', first_name: 'Ada', last_name: null, photo_url: null } }),
      );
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
