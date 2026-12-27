import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import { registerUser, uniqueId } from './helpers';

const REFRESH = '**/api/v1/auth/refresh';
// How long a refresh waits for one of the other tab, which gets its own 401 in far less.
const OTHER_TAB_MS = 1500;

/**
 * Holds a refresh until the other tab sends one too, so that two of them leave together, or
 * lets it go alone after a while. Returns the list of the statuses the refreshes came back with.
 */
async function recordRefreshes(context: BrowserContext): Promise<number[]> {
  const statuses: number[] = [];
  let arrived = 0;
  let letGo = () => {};
  const bothArrived = new Promise<void>((resolve) => {
    letGo = resolve;
  });
  await context.route(REFRESH, async (route) => {
    arrived += 1;
    if (arrived === 2) letGo();
    await Promise.race([
      bothArrived,
      new Promise((resolve) => setTimeout(resolve, OTHER_TAB_MS)),
    ]);
    await route.continue();
  });
  context.on('response', (response) => {
    if (response.url().endsWith('/auth/refresh')) statuses.push(response.status());
  });
  return statuses;
}

/** Leaves the context as it is once the access token has run out: only the refresh cookie. */
async function expireAccessToken(context: BrowserContext): Promise<void> {
  await context.clearCookies({ name: '__Host-access_token' });
}

async function expectSignedIn(page: Page): Promise<void> {
  await expect(page).toHaveURL('/projects');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  const status = await page.evaluate(async () => {
    const answer = await fetch('/api/v1/auth/me', { credentials: 'include' });
    return answer.status;
  });
  expect(status).toBe(200);
}

test.describe('One session in two tabs', () => {
  test('two tabs restored over an expired access token stay signed in', async ({
    page,
    context,
  }) => {
    await registerUser(page, `tabs-${uniqueId()}@example.com`);
    const second = await context.newPage();
    await second.goto('/projects');
    await expect(second.getByRole('heading', { level: 1 })).toBeVisible();

    const refreshes = await recordRefreshes(context);
    await expireAccessToken(context);
    await Promise.all([page.reload(), second.reload()]);

    await expect.poll(() => refreshes.length).toBeGreaterThan(0);
    await expectSignedIn(page);
    await expectSignedIn(second);
    expect(refreshes).toEqual([200]);
  });

  test('a refresh token presented a second time still ends the session', async ({
    page,
    context,
    baseURL,
  }) => {
    await registerUser(page, `reuse-${uniqueId()}@example.com`);
    const isRefresh = ({ name }: { name: string }) => name === '__Secure-refresh_token';
    const used = (await context.cookies(`${baseURL}/api/v1/auth`)).filter(isRefresh);
    expect(used).toHaveLength(1);
    await expireAccessToken(context);
    await page.reload();
    await expectSignedIn(page);

    await context.addCookies(used);
    await expireAccessToken(context);
    await page.reload();

    await expect(page).toHaveURL('/login');
  });
});

test('a page is given no token of its session to read', async ({ page }) => {
  const signIn = page.waitForResponse((response) => response.url().endsWith('/api/v1/auth/login'));
  await registerUser(page, `body-${uniqueId()}@example.com`);
  const signedIn = await (await signIn).json();

  // As a script of the page would do it.
  const renewed = await page.evaluate(async () => {
    const csrf = /__Host-csrf_token=([^;]+)/.exec(document.cookie)?.[1] ?? '';
    const answer = await fetch('/api/v1/auth/refresh', {
      method: 'POST',
      credentials: 'include',
      headers: { 'X-CSRF-Token': csrf },
    });
    return { status: answer.status, body: await answer.json() };
  });

  expect(signedIn).toMatchObject({ access_token: null, refresh_token: null, token_type: 'bearer' });
  expect(renewed.status).toBe(200);
  expect(renewed.body).toMatchObject({ access_token: null, refresh_token: null });
  await expectSignedIn(page);
});
