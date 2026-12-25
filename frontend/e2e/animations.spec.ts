import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';
import { fadedIn, hydrated, lookOn, openPage, seen, standsStill } from './heading-watch';

// One worker for the file, so that each browser builds the app once.
test.describe.configure({ mode: 'default' });

// The animations are a chunk of their own, which no page waits for.
const ANIMATIONS = /\/assets\/motion-features-[^/]+\.js$/;
const NAV = { name: 'Main navigation' };

let app: BuiltApp;

// eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from this pattern
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(180_000);
  app = await startBuiltApp({ prerendered: true });
});

test.afterAll(async () => {
  await app?.close();
});

/** Without the empty dots of the tour's last step, which end hidden. */
const hiddenElements = (page: Page) =>
  page.locator('#root').evaluate((root) =>
    [...root.querySelectorAll('*:not(div:empty)')]
      .filter((element) => Number(getComputedStyle(element).opacity) < 0.5)
      .map((element) => element.outerHTML.slice(0, 120)),
  );

test('Without the animations every page shows all it has', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  let refused = 0;
  await page.route(ANIMATIONS, async (route) => {
    await route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' });
    refused += 1;
  });

  await openPage(page, `${app.origin}/login`);
  await expect.poll(() => refused).toBeGreaterThan(0);
  await expect(page.getByRole('heading', { level: 1, name: 'Welcome Back' })).toBeVisible();
  expect(await hiddenElements(page)).toEqual([]);

  for (const [link, heading] of [
    ['About', 'About BeCoMe'],
    ['Case Studies', 'Case Studies'],
    ['FAQ', 'Frequently Asked Questions'],
  ]) {
    await page.getByRole('navigation', NAV).getByRole('link', { name: link }).click();
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    expect(await hiddenElements(page), heading).toEqual([]);
  }
  await page.getByRole('link', { name: 'BeCoMe', exact: true }).first().click();
  await expect(page.getByRole('heading', { level: 1, name: /Many expert opinions/ })).toBeVisible();
  expect(await hiddenElements(page)).toEqual([]);

  await page.setViewportSize({ width: 390, height: 800 });
  await page.getByRole('button', { name: 'Open menu' }).click();
  const menu = page.getByRole('region', { name: 'Mobile navigation' });
  await expect(menu.getByRole('link', { name: 'About' })).toBeVisible();
  expect(await hiddenElements(page)).toEqual([]);
  await page.getByRole('button', { name: 'Close menu' }).click();
  await expect(menu).toBeHidden();
  expect(errors).toEqual([]);
});

test('Without the animations the tour can be read to its end', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route(ANIMATIONS, (route) => route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' }));
  await page.route('**/api/v1/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/auth/me', (route) =>
    route.fulfill({
      json: { id: 'u1', email: 'ada@example.com', first_name: 'Ada', last_name: null, photo_url: null, is_email_verified: true },
    }),
  );
  await page.goto(`${app.origin}/onboarding`);

  const next = page.getByRole('button', { name: /^(Next|Let's Get Started|Get Started)$/i });
  for (const step of ['Welcome to BeCoMe', 'Create a Project', 'Invite Experts', 'Enter Your Opinion', 'View Results', 'Ask the assistant']) {
    await expect(page.getByRole('heading', { name: step })).toBeVisible();
    await expect.poll(() => hiddenElements(page), step).toEqual([]);
    if (step === 'Enter Your Opinion') {
      const shape = page.getByLabel('Triangle preview').locator('polygon');
      const before = await shape.getAttribute('points');
      await page.getByRole('spinbutton', { name: /upper/i }).fill('90');
      await expect(shape).not.toHaveAttribute('points', before ?? '');
      expect(await hiddenElements(page)).toEqual([]);
    }
    await next.click();
  }
  await expect(page.getByRole('heading', { name: "You're Ready!" })).toBeVisible();
  await expect.poll(() => hiddenElements(page)).toEqual([]);
  expect(errors).toEqual([]);
});

test('Animations that come late move nothing that is on the screen', async ({ page }) => {
  let arrive = () => {};
  const held = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  await page.route(ANIMATIONS, async (route) => {
    await held;
    await route.continue();
  });
  const arrived = page.waitForResponse(ANIMATIONS);

  await openPage(page, `${app.origin}/login`);
  await expect(page.getByRole('heading', { level: 1, name: 'Welcome Back' })).toBeVisible();
  arrive();
  await arrived;
  await lookOn(page);

  const states = await seen(page, 'Welcome Back');
  expect(states.map(({ opacity, hidden }) => ({ opacity, hidden }))).toEqual(states.map(() => ({ opacity: 1, hidden: 0 })));
  expect(new Set(states.map(({ top }) => top)).size).toBe(1);

  // They are there now: the next page enters with one.
  await page.getByRole('navigation', NAV).getByRole('link', { name: 'About' }).click();
  await standsStill(page, 'About BeCoMe');
  expect(await fadedIn(page)).toContain('About BeCoMe');
});

test('Animations that come before the chunk of a prerendered page leave its HTML alone', async ({ page }) => {
  let arrive = () => {};
  const held = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  await page.route(/\/assets\/About-[^/]+\.js$/, async (route) => {
    await held;
    await route.continue();
  });
  const arrived = page.waitForResponse(ANIMATIONS);

  await openPage(page, `${app.origin}/about`);
  const heading = await page.waitForSelector('h1');
  await arrived;
  await lookOn(page);
  arrive();
  await hydrated(page);

  expect(await heading.evaluate((element) => element.isConnected)).toBe(true);
  expect(await fadedIn(page)).toEqual([]);
});

test('With reduced motion a page fades in without moving', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const arrived = page.waitForResponse(ANIMATIONS);
  await openPage(page, `${app.origin}/faq`);
  await hydrated(page);
  await arrived;
  await lookOn(page);

  await page.getByRole('navigation', NAV).getByRole('link', { name: 'About' }).click();
  await standsStill(page, 'About BeCoMe');

  const states = await seen(page, 'About BeCoMe');
  expect(await fadedIn(page)).toContain('About BeCoMe');
  // It is put where the entrance ends in one step; a slide would pass through the places between.
  expect(new Set(states.map(({ top }) => top)).size).toBeLessThanOrEqual(2);
});
