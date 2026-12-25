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
    /** Each heading as it came into the page, with the opacity it started from. */
    headingsAdded: { text: string; opacity: number }[];
  }
}

const NAV = { name: 'Main navigation' };

/** Signs the visitor out and follows the heading of the page from its first frame. */
async function openPage(page: Page, address: string, language: 'en' | 'cs' = 'en') {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.addInitScript((stored) => {
    localStorage.setItem('become-language', stored);
    window.headingSeen = [];
    const opacityOf = (heading: Element) => {
      let opacity = 1;
      for (let node: Element | null = heading; node; node = node.parentElement) {
        opacity *= Number(getComputedStyle(node).opacity);
      }
      return Math.round(opacity * 100) / 100;
    };
    const look = () => {
      const heading = document.querySelector('#root h1');
      const now = { text: '', opacity: 0, top: 0, hidden: 0 };
      // Playwright's trace reads styles before the stylesheet is there, and Firefox then lays the page out
      // without it. A browser's own margin on the body tells such a frame.
      const styled = heading && getComputedStyle(document.body).marginTop === '0px';
      if (styled && getComputedStyle(heading).visibility === 'visible') {
        now.text = heading.textContent ?? '';
        now.opacity = opacityOf(heading);
        now.top = Math.round(heading.getBoundingClientRect().top + window.scrollY);
        now.hidden = [...document.querySelectorAll('#root main *')].filter(
          (element) => Number(getComputedStyle(element).opacity) < 0.5,
        ).length;
      }
      const last = window.headingSeen[window.headingSeen.length - 1];
      // Nothing is recorded before the first heading; a heading that is gone again is an empty entry.
      if ((last || now.text !== '') && JSON.stringify(last) !== JSON.stringify(now)) window.headingSeen.push(now);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);

    // An entrance can be over by the next frame of a busy machine, so its start is taken from here.
    window.headingsAdded = [];
    new MutationObserver((changes) => {
      for (const added of changes.flatMap((change) => [...change.addedNodes])) {
        const heading = added instanceof Element && (added.matches('h1') ? added : added.querySelector('h1'));
        if (heading) window.headingsAdded.push({ text: heading.textContent ?? '', opacity: opacityOf(heading) });
      }
    }).observe(document, { childList: true, subtree: true });
  }, language);
  // Not for the document to be ready, which waits for the app's script.
  await page.goto(`${app.origin}${address}`, { waitUntil: 'commit' });
}

const hydrated = (page: Page) =>
  expect
    .poll(() => page.locator('h1').evaluate((h1) => Object.keys(h1).some((key) => key.startsWith('__reactFiber$'))), {
      timeout: 15_000,
    })
    .toBe(true);

const seen = (page: Page, text: string) =>
  page.evaluate((wanted) => window.headingSeen.filter((entry) => entry.text.includes(wanted)), text);

/** Looks on for longer than an entrance takes, and for some frames: a busy machine can take seconds over one. */
async function lookOn(page: Page) {
  await expect
    .poll(() => page.evaluate(() => window.headingSeen.length), { message: 'A frame has shown the heading', timeout: 15_000 })
    .toBeGreaterThan(0);
  await page.evaluate(
    () =>
      new Promise<void>((done) => {
        const start = performance.now();
        let frames = 0;
        const next = () => {
          frames += 1;
          if (frames >= 5 && performance.now() - start > 800) done();
          else requestAnimationFrame(next);
        };
        requestAnimationFrame(next);
      }),
  );
}

/** The headings that came into the page hidden, to fade in. */
const fadedIn = (page: Page) =>
  page.evaluate(() => window.headingsAdded.filter(({ opacity }) => opacity < 1).map(({ text }) => text));

/** Waits until the heading stands where its entrance ends. */
const standsStill = (page: Page, text: string) =>
  expect.poll(async () => (await seen(page, text)).pop()?.opacity, { timeout: 15_000 }).toBe(1);

test.describe('Without JavaScript', () => {
  test.use({ javaScriptEnabled: false });

  test('every prerendered page shows all of its text', async ({ page }) => {
    const pages = globSync('**/index.html', { cwd: app.dist }).map((file) => `/${path.posix.dirname(file)}`.replace('/.', '/'));
    expect(pages.length).toBeGreaterThanOrEqual(10);

    for (const address of [...pages, '/nowhere']) {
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

test('A page without prerendered HTML plays its entrance', async ({ page }) => {
  await openPage(page, '/login');

  await standsStill(page, 'Welcome Back');
  expect(await fadedIn(page)).toContain('Welcome Back');
});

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
