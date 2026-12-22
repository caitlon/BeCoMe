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
async function openApp(page: Page, path: string) {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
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
    await page.waitForLoadState('networkidle');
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

test('a chunk of the assistant that is gone loads nothing and leaves the page alone', async ({ page }) => {
  // Held back until the page is on screen: before that no failure reloads anything.
  let pageShown = () => {};
  const shown = new Promise<void>((resolve) => {
    pageShown = resolve;
  });
  await page.route(/\/assets\/triggers-[^/]+\.js$/, async (route) => {
    await shown;
    await route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' });
  });
  const loads = await openApp(page, '/faq');
  const caught = page.waitForEvent('console', (message) => message.text().includes('React rendering error'));

  pageShown();
  await caught;
  await page.getByRole('navigation').getByRole('link', { name: 'About' }).click();

  await expect(page).toHaveURL(`${app.origin}/about`);
  await expect(page.getByRole('heading', { level: 1, name: 'About BeCoMe' })).toBeVisible();
  await expect(errorScreen(page)).toBeHidden();
  expect(loads).toEqual([]);
});
