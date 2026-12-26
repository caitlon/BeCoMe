import { globSync } from 'node:fs';
import path from 'node:path';
import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';
import { fadedIn, hydrated, lookOn, openPage as openWatched, standsStill } from './heading-watch';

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

const NAV = { name: 'Main navigation' };

const openPage = (page: Page, address: string, language: 'en' | 'cs' = 'en') =>
  openWatched(page, `${app.origin}${address}`, language);

test.describe('Without JavaScript', () => {
  test.use({ javaScriptEnabled: false });

  test('every prerendered page shows all of its text', async ({ page }) => {
    const english = globSync('**/index.html', { cwd: app.dist }).map((file) => `/${path.posix.dirname(file)}`.replace('/.', '/'));
    const czech = globSync('**/index.cs.html', { cwd: app.dist }).map((file) => `/${file}`);
    expect(english.length).toBeGreaterThanOrEqual(10);
    expect(czech).toHaveLength(english.length);

    for (const address of [...english, ...czech, '/nowhere']) {
      await page.goto(`${app.origin}${address}`);
      const hidden = await page.locator('main').evaluate((main) =>
        [main, ...main.querySelectorAll('*')]
          .filter((element) => Number(getComputedStyle(element).opacity) < 0.5)
          .map((element) => `${element.tagName} ${element.textContent?.trim().slice(0, 40)}`),
      );
      expect(hidden, address).toEqual([]);
      await expect(page.locator('main h1'), address).toBeVisible();
      await expect(page.locator('main').locator('h1, h2, h3').last(), address).toBeVisible();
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
    // An entrance would move the heading after React has taken the page over.
    await lookOn(page);

    const states = await page.evaluate(() => window.headingSeen);
    expect(states.map((state) => state.text)).toEqual(states.map(() => 'About BeCoMe'));
    expect(await fadedIn(page)).toEqual([]);
    expect(states.map((state) => state.opacity)).toEqual(states.map(() => 1));
    expect(states.map((state) => state.hidden)).toEqual(states.map(() => 0));
    expect(new Set(states.map((state) => state.top)).size).toBe(1);
    expect(errors).toEqual([]);
  });
}

for (const { what, address, language, first, last } of [
  {
    what: 'The page of a Czech visitor whose app comes late',
    address: '/about',
    language: 'cs',
    first: 'About BeCoMe',
    last: 'O metodě BeCoMe',
  },
  { what: 'The 404 page', address: '/nowhere', language: 'en', first: '404', last: '404' },
] as const) {
  test(`${what} takes the place of the prerendered one in one frame`, async ({ page }) => {
    let arrive = () => {};
    const held = new Promise<void>((resolve) => {
      arrive = resolve;
    });
    await page.route(/\/assets\/index-[^/]+\.js$/, async (route) => {
      await held;
      await route.continue();
    });
    // The page itself is another download, and no loader may show while it comes.
    await page.route(/\/assets\/(About|NotFound)-[^/]+\.js$/, async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 700));
      await route.continue();
    });

    await openPage(page, address, language);
    // A Czech visitor sees the English HTML only after three seconds without the app.
    await standsStill(page, first);
    arrive();
    await expect(page.getByRole('heading', { level: 1, name: last })).toBeVisible({ timeout: 15_000 });
    await hydrated(page);
    await lookOn(page);

    const states = await page.evaluate(() => window.headingSeen);
    expect(states[0].text).toBe(first);
    expect(states[states.length - 1].text).toBe(last);
    expect(await fadedIn(page)).toEqual([]);
    expect(states.map((state) => state.opacity)).toEqual(states.map(() => 1));
    expect(states.map((state) => state.hidden)).toEqual(states.map(() => 0));
  });
}

test('A Czech visitor who asks an English page for Czech before the app is there stays in Czech', async ({ page }) => {
  let arrive = () => {};
  const held = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  await page.route(/\/assets\/index-[^/]+\.js$/, async (route) => {
    await held;
    await route.continue();
  });
  await openPage(page, '/about', 'cs');
  // The English HTML shows after three seconds without the app.
  await standsStill(page, 'About BeCoMe');
  await page.getByRole('button', { name: 'EN, switch to Čeština' }).click();

  arrive();
  await expect(page.getByRole('heading', { level: 1, name: 'O metodě BeCoMe' })).toBeVisible({ timeout: 15_000 });
  await hydrated(page);
  await lookOn(page);
  await expect(page.locator('html')).toHaveAttribute('lang', 'cs');
  expect(await page.evaluate(() => localStorage.getItem('become-language'))).toBe('cs');
});

test.describe('A click before the app is there is answered once it is', () => {
  test.use({ colorScheme: 'dark' });

  for (const { what, address, stored = null, button, result } of [
    {
      what: 'the theme',
      address: '/about',
      button: 'Switch to dark mode',
      result: (page: Page) => expect(page.locator('html')).toHaveClass(/\blight\b/),
    },
    {
      what: 'the theme, chosen on an earlier visit',
      address: '/about',
      stored: 'dark',
      button: 'Switch to dark mode',
      result: (page: Page) => expect(page.locator('html')).toHaveClass(/\blight\b/),
    },
    {
      what: 'the theme, on the 404 page',
      address: '/nowhere',
      button: 'Switch to dark mode',
      result: (page: Page) => expect(page.locator('html')).toHaveClass(/\blight\b/),
    },
    {
      what: 'a question',
      address: '/faq',
      button: 'What is BeCoMe?',
      result: (page: Page) =>
        expect(page.getByRole('button', { name: 'What is BeCoMe?' })).toHaveAttribute('aria-expanded', 'true'),
    },
  ]) {
    test(what, async ({ page }) => {
      let arrive = () => {};
      const held = new Promise<void>((resolve) => {
        arrive = resolve;
      });
      await page.route(/\/assets\/index-[^/]+\.js$/, async (route) => {
        await held;
        await route.continue();
      });
      await page.addInitScript((theme) => {
        if (theme) localStorage.setItem('become-theme', theme);
      }, stored);
      await openPage(page, address);
      await standsStill(page, '');
      await page.getByRole('button', { name: button }).click();

      arrive();
      await hydrated(page);
      await result(page);
    });
  }
});

for (const { language, heading } of [
  { language: 'en', heading: 'About BeCoMe' },
  { language: 'cs', heading: 'O metodě BeCoMe' },
] as const) {
  test(`A visitor who has scrolled before the app came keeps their place (${language})`, async ({ page }) => {
    let arrive = () => {};
    const held = new Promise<void>((resolve) => {
      arrive = resolve;
    });
    await page.route(/\/assets\/index-[^/]+\.js$/, async (route) => {
      await held;
      await route.continue();
    });
    await openPage(page, '/about', language);
    // Once it has its styles, not once it is in a document that still waits for its stylesheet.
    await standsStill(page, 'About BeCoMe');
    await page.evaluate(() => window.scrollTo(0, 500));

    arrive();
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeAttached();
    await hydrated(page);
    await lookOn(page);

    expect(await page.evaluate(() => window.scrollY)).toBe(500);
    await expect(page.getByRole('navigation').first()).not.toHaveCSS('box-shadow', 'none');
  });
}

test('A page reached inside the site starts at the top and plays its entrance, the first one too on the way back', async ({ page }) => {
  await openPage(page, '/');
  await hydrated(page);
  await lookOn(page);
  const opened = await page.evaluate(() => window.headingSeen);
  expect(opened[0].text).toContain('Many expert opinions');
  expect(opened.map((state) => state.opacity)).toEqual(opened.map(() => 1));
  expect(await fadedIn(page)).toEqual([]);

  await page.evaluate(() => window.scrollTo(0, 900));

  await page.getByRole('navigation', NAV).getByRole('link', { name: 'About' }).click();
  await standsStill(page, 'About BeCoMe');
  expect(await fadedIn(page)).toContain('About BeCoMe');
  expect(await page.evaluate(() => window.scrollY)).toBe(0);

  await page.evaluate(() => {
    window.headingSeen = [];
    window.headingsAdded = [];
  });
  await page.goBack();
  await standsStill(page, 'Many expert opinions');
  expect(await fadedIn(page)).toContainEqual(expect.stringContaining('Many expert opinions'));
});
