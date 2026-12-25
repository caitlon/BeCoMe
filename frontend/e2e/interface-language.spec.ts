import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';
import { hydrated, isHydrated } from './heading-watch';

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
    shownTexts: string[];
  }
}

const CZECH_TEXTS = /\/assets\/cs-[^/]+\.js$/;

/** Every text the app has shown since the page opened, one entry per change, looked at in each frame. */
async function recordShownTexts(page: Page) {
  await page.addInitScript(() => {
    window.shownTexts = [];
    const look = () => {
      const root = document.getElementById('root');
      const text = root && getComputedStyle(root).visibility === 'visible' ? root.innerText.trim() : '';
      if (text !== '' && window.shownTexts[window.shownTexts.length - 1] !== text) window.shownTexts.push(text);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
}

async function visit(page: Page, path: string, language: 'en' | 'cs') {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.addInitScript((stored) => {
    if (localStorage.getItem('become-language') === null) localStorage.setItem('become-language', stored);
  }, language);
  await recordShownTexts(page);
  await page.goto(`${app.origin}${path}`, { waitUntil: 'domcontentloaded' });
}

const heading = (page: Page, name: string | RegExp) => page.getByRole('heading', { level: 1, name });
const switcher = (page: Page) => page.getByRole('navigation').getByRole('button', { name: /^(EN|CS), / });

/** A name the texts are filed under, such as "nav.signIn", which shows when its text is missing. */
const KEY = /\b(nav|hero|form|login|meta|footer|a11y|howItWorks|pageTitle)\.[a-z]\w+/;

for (const { path, english, czech } of [
  { path: '/', english: 'Many expert opinions,', czech: 'Mnoho názorů expertů,' },
  { path: '/about', english: 'About BeCoMe', czech: 'O metodě BeCoMe' },
  { path: '/login', english: 'Welcome Back', czech: 'Vítejte zpět' },
]) {
  test(`${path} shows a Czech visitor Czech from the first text on`, async ({ page }) => {
    // Later than the app, so that an app that does not wait for the texts is seen in English.
    await page.route(CZECH_TEXTS, async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 500));
      await route.continue();
    });
    await visit(page, path, 'cs');
    await expect(heading(page, new RegExp(czech))).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'cs');

    const shown = await page.evaluate(() => window.shownTexts);
    expect(shown.length).toBeGreaterThan(0);
    for (const text of shown) {
      expect(text).not.toContain(english);
      expect(text).not.toContain('Get Started');
      expect(text).not.toMatch(KEY);
    }
  });

  test(`${path} shows an English visitor English and asks for no Czech`, async ({ page }) => {
    const asked: string[] = [];
    page.on('request', (request) => {
      if (CZECH_TEXTS.test(request.url())) asked.push(request.url());
    });
    const errors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error' && !message.text().includes('401')) errors.push(message.text());
    });

    await visit(page, path, 'en');
    await expect(heading(page, new RegExp(english))).toBeVisible();
    // React reports a page that differs from its HTML while it takes the page over, which has
    // happened once it holds the heading.
    await hydrated(page);

    const shown = await page.evaluate(() => window.shownTexts);
    for (const text of shown) {
      expect(text).not.toContain(czech);
      expect(text).not.toMatch(KEY);
    }
    expect(asked).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test('a switch goes from complete English to complete Czech and back, also when it comes before the app', async ({ page }) => {
  let pageCodeArrives = () => {};
  const pageCodeHeld = new Promise<void>((resolve) => {
    pageCodeArrives = resolve;
  });
  await page.route(/\/assets\/About-[^/]+\.js$/, async (route) => {
    await pageCodeHeld;
    await route.continue();
  });
  // Held back, so that the page has to live with the wait.
  let arrive = () => {};
  const held = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  await page.route(CZECH_TEXTS, async (route) => {
    await held;
    await route.continue();
  });
  await visit(page, '/about', 'en');
  await expect(heading(page, 'About BeCoMe')).toBeVisible();

  const asked = page.waitForRequest(CZECH_TEXTS);
  expect(await isHydrated(page)).toBe(false);
  await switcher(page).click();
  pageCodeArrives();
  await asked;
  await expect(heading(page, 'About BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');

  arrive();
  await expect(heading(page, 'O metodě BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'cs');
  await expect(page.getByText('Přejít k hlavnímu obsahu')).toBeAttached();
  await expect(page).toHaveTitle('O metodě - BeCoMe');

  await switcher(page).click();
  await expect(heading(page, 'About BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');

  const shown = await page.evaluate(() => window.shownTexts);
  for (const text of shown) {
    expect(text).not.toMatch(KEY);
    expect(text.includes('About BeCoMe') && text.includes('O metodě BeCoMe')).toBe(false);
  }
});

test('Czech texts that did not load come on the next page, which is English until then', async ({ page }) => {
  // Twice: the page's own request ahead of the app, and the app's.
  await page.route(CZECH_TEXTS, (route) => route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' }), {
    times: 2,
  });
  await visit(page, '/about', 'cs');

  await expect(heading(page, 'About BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');

  await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();

  await expect(heading(page, 'Časté dotazy')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'cs');
});
