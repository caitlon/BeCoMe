import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';

// One worker for the file, so that each browser builds the app once.
test.describe.configure({ mode: 'default' });

const TRACKER = 'https://tracker.invalid';
const TRACKER_CHUNK = /\/assets\/sentry-[^/]+\.js$/;

let app: BuiltApp;

// eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from this pattern
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(180_000);
  app = await startBuiltApp({ sentryDsn: 'https://public@tracker.invalid/1' });
});

test.afterAll(async () => {
  await app?.close();
});

/** Collects what the app sends to the tracker, which answers nothing else. */
async function recordReports(page: Page) {
  const reports: string[] = [];
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.route(`${TRACKER}/**`, (route) => {
    reports.push(route.request().postData() ?? '');
    return route.fulfill({ status: 200, json: {}, headers: { 'Access-Control-Allow-Origin': '*' } });
  });
  return reports;
}

test('an error from before the tracker has loaded is reported', async ({ page }) => {
  const reports = await recordReports(page);
  // The module scripts have run by then, and the first page is not there yet. The event is made by
  // hand, because WebKit hides the error of a script that Playwright adds.
  await page.addInitScript(() => {
    document.addEventListener('DOMContentLoaded', () => {
      const error = new Error('Load failed');
      window.dispatchEvent(new ErrorEvent('error', { error, message: error.message }));
    });
  });

  await page.goto(`${app.origin}/about`);

  await expect.poll(() => reports.filter((report) => report.includes('Load failed'))).toHaveLength(1);
  expect(reports.find((report) => report.includes('Load failed'))).toContain('"handled":false');
  await expect(page.getByRole('heading', { level: 1, name: 'About BeCoMe' })).toBeVisible();
});

test('the tracker loads after the page and reports what comes later', async ({ page }) => {
  const reports = await recordReports(page);
  let shownFirst: boolean | undefined;
  await page.route(TRACKER_CHUNK, async (route) => {
    shownFirst = await page.getByRole('heading', { level: 1 }).isVisible();
    await route.continue();
  });

  const loaded = page.waitForResponse(TRACKER_CHUNK);
  await page.goto(`${app.origin}/about`);
  await loaded;
  expect(shownFirst).toBe(true);

  await page.evaluate(() => {
    setTimeout(() => {
      throw new Error('Network request failed');
    });
  });
  await expect.poll(() => reports.filter((report) => report.includes('Network request failed'))).toHaveLength(1);
});
