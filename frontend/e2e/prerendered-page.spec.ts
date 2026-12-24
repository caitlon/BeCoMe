import { globSync } from 'node:fs';
import path from 'node:path';
import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';

// One worker for the file, so that each browser builds the app once.
test.describe.configure({ mode: 'default' });

let app: BuiltApp;

// eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from this pattern
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(180_000);
  app = await startBuiltApp({ prerendered: true });
});

test.afterAll(async () => {
  await app?.close();
});

declare global {
  interface Window {
    /** The page's heading and how many elements are hidden, one entry per change, looked at in each frame. */
    headingSeen: { text: string; opacity: number; top: number; hidden: number }[];
  }
}

const NAV = { name: 'Main navigation' };

/** Signs the visitor out and follows the heading of the page from its first frame. */
async function openPage(page: Page, address: string, language: 'en' | 'cs' = 'en') {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.addInitScript((stored) => {
    localStorage.setItem('become-language', stored);
    window.headingSeen = [];
    const look = () => {
      const heading = document.querySelector('#root h1');
      if (heading && getComputedStyle(heading).visibility === 'visible') {
        let opacity = 1;
        for (let node: Element | null = heading; node; node = node.parentElement) {
          opacity *= Number(getComputedStyle(node).opacity);
        }
        const now = {
          text: heading.textContent ?? '',
          opacity: Math.round(opacity * 100) / 100,
          top: Math.round(heading.getBoundingClientRect().top + window.scrollY),
          hidden: [...document.querySelectorAll('#root main *')].filter(
            (element) => Number(getComputedStyle(element).opacity) < 0.5,
          ).length,
        };
        if (JSON.stringify(window.headingSeen[window.headingSeen.length - 1]) !== JSON.stringify(now)) {
          window.headingSeen.push(now);
        }
      }
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  }, language);
  await page.goto(`${app.origin}${address}`, { waitUntil: 'domcontentloaded' });
}

const hydrated = (page: Page) =>
  expect
    .poll(() => page.locator('h1').evaluate((h1) => Object.keys(h1).some((key) => key.startsWith('__reactFiber$'))))
    .toBe(true);

const seen = (page: Page, text: string) =>
  page.evaluate((wanted) => window.headingSeen.filter((entry) => entry.text.includes(wanted)), text);

const lastOpacity = async (page: Page, text: string) => (await seen(page, text)).pop()?.opacity;

test.describe('Without JavaScript', () => {
  test.use({ javaScriptEnabled: false });

  test('every prerendered page shows all of its text', async ({ page }) => {
    const pages = globSync('**/index.html', { cwd: app.dist }).map((file) => `/${path.posix.dirname(file)}`.replace('/.', '/'));
    expect(pages.length).toBeGreaterThanOrEqual(10);

    for (const address of pages) {
      await page.goto(`${app.origin}${address}`);
      const hidden = await page.locator('main').evaluate((main) =>
        [main, ...main.querySelectorAll('*')]
          .filter((element) => Number(getComputedStyle(element).opacity) < 0.5)
          .map((element) => `${element.tagName} ${element.textContent?.trim().slice(0, 40)}`),
      );
      expect(hidden, address).toEqual([]);
      await expect(page.locator('main h1'), address).toBeVisible();
      await expect(page.locator('main').locator('h2, h3').last(), address).toBeVisible();
    }
  });
});

for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  test(`The page a person opens stands still from the first frame on (motion: ${reducedMotion})`, async ({ page }) => {
    const errors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error' && !message.text().includes('401')) errors.push(message.text());
    });
    await page.emulateMedia({ reducedMotion });

    await openPage(page, '/about');
    await hydrated(page);
    // Longer than an entrance, which would move the heading after React has taken the page over.
    await page.waitForTimeout(800);

    const states = await seen(page, 'About BeCoMe');
    expect(states.map((state) => state.opacity)).toEqual(states.map(() => 1));
    expect(states.map((state) => state.hidden)).toEqual(states.map(() => 0));
    expect(new Set(states.map((state) => state.top)).size).toBe(1);
    expect(errors).toEqual([]);
  });
}

test('A Czech visitor sees nothing disappear, however late the app comes', async ({ page }) => {
  // Later than the three seconds after which the page shows its English HTML.
  await page.route(/\/assets\/index-[^/]+\.js$/, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 4_000));
    await route.continue();
  });

  await openPage(page, '/about', 'cs');
  await expect(page.getByRole('heading', { level: 1, name: 'O metodě BeCoMe' })).toBeVisible({ timeout: 15_000 });
  await page.waitForTimeout(800);

  const states = await page.evaluate(() => window.headingSeen);
  expect(states.map((state) => state.opacity)).toEqual(states.map(() => 1));
  expect(states.map((state) => state.hidden)).toEqual(states.map(() => 0));
});

test('A page without prerendered HTML plays its entrance', async ({ page }) => {
  await openPage(page, '/login');

  await expect.poll(() => lastOpacity(page, 'Welcome Back')).toBe(1);
  expect((await seen(page, 'Welcome Back'))[0].opacity).toBeLessThan(0.5);
});

test('A card of the page a person opens still rises under the pointer', async ({ page }) => {
  await openPage(page, '/');
  await hydrated(page);
  const card = page.locator('a[href="/case-study/budget"]');
  await card.scrollIntoViewIfNeeded();
  const top = () => card.evaluate((element) => element.getBoundingClientRect().top);
  const before = await top();

  await card.hover();

  await expect.poll(async () => Math.round(before - (await top()))).toBe(4);
});

test('A page reached inside the site plays its entrance, the first one too on the way back', async ({ page }) => {
  await openPage(page, '/');
  await hydrated(page);
  await page.waitForTimeout(800);
  expect((await seen(page, 'Many expert opinions')).every((state) => state.opacity === 1)).toBe(true);

  await page.getByRole('navigation', NAV).getByRole('link', { name: 'About' }).click();
  await expect.poll(() => lastOpacity(page, 'About BeCoMe')).toBe(1);
  expect((await seen(page, 'About BeCoMe'))[0].opacity).toBeLessThan(0.5);

  await page.evaluate(() => {
    window.headingSeen = [];
  });
  await page.goBack();
  await expect.poll(() => lastOpacity(page, 'Many expert opinions')).toBe(1);
  expect((await seen(page, 'Many expert opinions'))[0].opacity).toBeLessThan(0.5);
});
