import { globSync } from 'node:fs';
import path from 'node:path';
import { test, expect, type Page } from '@playwright/test';
import faqCs from '../src/i18n/locales/cs/faq.json' with { type: 'json' };
import faqEn from '../src/i18n/locales/en/faq.json' with { type: 'json' };
import { startBuiltApp, type BuiltApp } from './built-app';
import { fadedIn, hydrated, isHydrated, lookOn, openPage as openWatched, standsStill } from './heading-watch';
import { tabKey } from './tab-key';

declare global {
  interface Window {
    /** The heights of the answers' rows, one entry per change from the first styled frame on. */
    rowHeights: string[];
    /** The most answers a screen reader could read in one of these frames. */
    answersRead: number;
  }
}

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

const faqEntries = (faq: typeof faqEn) =>
  [faq.method, faq.fuzzyNumbers, faq.results, faq.application, faq.troubleshooting]
    .flatMap((category) => Object.values(category))
    .filter((entry): entry is { question: string; answer: string } => typeof entry !== 'string');

const ENTRIES = faqEntries(faqEn);

const answerOf = (page: Page, { answer }: { answer: string }) => page.getByText(answer, { exact: true });
const questionOf = (page: Page, { question }: { question: string }) =>
  page.getByRole('button', { name: question, exact: true });

/** Words of the last answer and of no other text of the page. */
const PHRASE = 'recalculated right away';

/** A part of an answer that the accessibility snapshot writes as it stands, without quotes or escapes. */
const inSnapshot = ({ answer }: { answer: string }) => answer.split(/['":]/)[0].slice(0, 40);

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

  for (const [address, faq] of [
    ['/faq', faqEn],
    ['/faq/index.cs.html', faqCs],
  ] as const) {
    test(`every answer of ${address} can be read`, async ({ page }) => {
      await page.goto(`${app.origin}${address}`);

      expect(faqEntries(faq).length).toBeGreaterThan(0);
      for (const entry of faqEntries(faq)) {
        await expect(answerOf(page, entry)).toBeVisible();
        // A closed row is clipped to no height, which the check above does not see.
        expect(await answerOf(page, entry).evaluate((text) => {
          const row = text.parentElement!.parentElement!;
          return row.getBoundingClientRect().height >= text.getBoundingClientRect().height;
        }), entry.question).toBe(true);
      }
    });
  }
});

test('The answers of the FAQ are closed before the app is there', async ({ page }) => {
  await page.route(/\/assets\/index-[^/]+\.js$/, () => new Promise(() => {}));
  await openPage(page, '/faq');
  await standsStill(page, 'Frequently Asked Questions');
  expect(await isHydrated(page)).toBe(false);

  for (const entry of ENTRIES) {
    await expect(answerOf(page, entry)).toBeAttached();
    await expect(answerOf(page, entry), entry.question).toBeHidden();
  }
  const closed = await page.locator('main').ariaSnapshot();
  for (const entry of ENTRIES) expect(closed).not.toContain(inSnapshot(entry));
});

// A link as search engines write it: the browser looks for its text while the page loads, app or no app.
// Chromium and WebKit look once the entry script has run, which the chunk of the page can come long after.
for (const { when, late, visitedBefore } of [
  { when: 'with the app on time', late: null, visitedBefore: false },
  { when: 'with its files already there', late: null, visitedBefore: true },
  { when: 'with a late entry script', late: /\/assets\/index-[^/]+\.js$/, visitedBefore: false },
  { when: 'with a late chunk of the page', late: /\/assets\/FAQ-[^/]+\.js$/, visitedBefore: false },
]) {
  test(`A link to a text in a closed answer opens it on a first load, ${when}`, async ({ page, context }) => {
    const entry = ENTRIES[ENTRIES.length - 1];
    if (visitedBefore) {
      // Another tab, so that the browser has the files and reads the page as fast as it can.
      const earlier = await context.newPage();
      await openPage(earlier, '/faq');
      await hydrated(earlier);
      await earlier.close();
    }
    const errors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error' && !message.text().includes('401')) errors.push(message.text());
    });
    page.on('pageerror', (error) => errors.push(error.message));
    let arrive = () => {};
    if (late) {
      const held = new Promise<void>((resolve) => {
        arrive = resolve;
      });
      await page.route(late, async (route) => {
        await held;
        await route.continue();
      });
    }

    await openPage(page, `/faq#:~:text=${encodeURIComponent(PHRASE)}`);
    if (late) {
      await standsStill(page, 'Frequently Asked Questions');
      // With only the page's chunk missing, every browser has found the text by now.
      if (late.source.includes('FAQ')) await expect(answerOf(page, entry)).toBeInViewport({ ratio: 1 });
      expect(await isHydrated(page)).toBe(false);
      arrive();
    }
    await hydrated(page);
    await lookOn(page);

    await expect(questionOf(page, entry)).toHaveAttribute('aria-expanded', 'true');
    await expect(answerOf(page, entry)).toBeInViewport({ ratio: 1 });
    await questionOf(page, entry).click();
    await expect(questionOf(page, entry)).toHaveAttribute('aria-expanded', 'false');
    await expect(answerOf(page, entry).locator('..')).toHaveAttribute('hidden', 'until-found');
    await expect(answerOf(page, entry)).toBeHidden();
    expect(errors).toEqual([]);
  });
}

for (const { what, link, click } of [
  { what: 'the first of two found answers of a category stays open', link: ["Make sure you're signed", PHRASE], click: false },
  { what: 'a click that closes the found answer counts', link: [PHRASE], click: true },
]) {
  test(`On a page that waits for its code ${what}`, async ({ page }) => {
    let arrive = () => {};
    const held = new Promise<void>((resolve) => {
      arrive = resolve;
    });
    await page.route(/\/assets\/FAQ-[^/]+\.js$/, async (route) => {
      await held;
      await route.continue();
    });
    const entry = ENTRIES.find(({ answer }) => answer.includes(link[0]))!;
    await openPage(page, `/faq#:~:${link.map((text) => `text=${encodeURIComponent(text)}`).join('&')}`);
    await expect(answerOf(page, entry)).toBeInViewport({ ratio: 1 });
    if (click) await questionOf(page, entry).click();
    expect(await isHydrated(page)).toBe(false);
    arrive();
    await hydrated(page);
    await lookOn(page);

    await expect(questionOf(page, entry)).toHaveAttribute('aria-expanded', String(!click));
    await expect(page.locator('main [aria-expanded="true"]')).toHaveCount(click ? 0 : 1);
  });
}

/** Records, frame by frame, how high the answers' rows are and how many answers can be read. */
const watchAnswers = (page: Page) =>
  page.addInitScript(() => {
    window.rowHeights = [];
    window.answersRead = 0;
    const look = () => {
      const rows = [...document.querySelectorAll('#root main h3 + div')];
      // As in heading-watch.ts: a frame without the stylesheet has the browser's margin on the body.
      if (rows.length > 0 && getComputedStyle(document.body).marginTop === '0px') {
        const now = rows.map((row) => row.getBoundingClientRect().height).join();
        if (window.rowHeights[window.rowHeights.length - 1] !== now) window.rowHeights.push(now);
        const texts = rows.map((row) => [...row.querySelectorAll('div')].pop()!);
        const read = texts.filter((text) => text.checkVisibility({ visibilityProperty: true }));
        window.answersRead = Math.max(window.answersRead, read.length);
      }
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });

test('The answers of the FAQ are closed on a page reached inside the site, and searched there too', async ({ page }) => {
  await watchAnswers(page);
  await openPage(page, '/about');
  await hydrated(page);
  await page.getByRole('navigation', NAV).getByRole('link', { name: 'FAQ' }).click();
  await standsStill(page, 'Frequently Asked Questions');
  await lookOn(page);

  expect(await page.evaluate(() => window.rowHeights)).toEqual([ENTRIES.map(() => 0).join()]);
  expect(await page.evaluate(() => window.answersRead)).toBe(0);

  const entry = ENTRIES[ENTRIES.length - 1];
  await page.goto(`${app.origin}/faq#:~:text=${encodeURIComponent(PHRASE)}`);
  await expect(questionOf(page, entry)).toHaveAttribute('aria-expanded', 'true');
  await expect(answerOf(page, entry)).toBeInViewport({ ratio: 1 });
});

test.describe('The answers of the FAQ', () => {
  const errors: string[] = [];

  test.beforeEach(async ({ page }) => {
    errors.length = 0;
    page.on('console', (message) => {
      if (message.type() === 'error' && !message.text().includes('401')) errors.push(message.text());
    });
    page.on('pageerror', (error) => errors.push(error.message));
    await watchAnswers(page);
    await openPage(page, '/faq');
    await hydrated(page);
    await lookOn(page);
  });

  test.afterEach(() => {
    expect(errors).toEqual([]);
  });

  test('are out of sight and out of the accessibility tree while closed', async ({ page }) => {
    for (const entry of ENTRIES) {
      await expect(answerOf(page, entry)).toBeAttached();
      await expect(answerOf(page, entry), entry.question).toBeHidden();
    }
    const closed = await page.locator('main').ariaSnapshot();
    for (const entry of ENTRIES) expect(closed).not.toContain(inSnapshot(entry));
    expect(closed).not.toContain('- region');
    // Nothing has moved since the page appeared.
    expect(await page.evaluate(() => window.rowHeights)).toEqual([ENTRIES.map(() => 0).join()]);
    expect(await page.evaluate(() => window.answersRead)).toBe(0);

    // The same look finds an answer once it is open, and the region that names it.
    const [first] = ENTRIES;
    await questionOf(page, first).click();
    await expect(page.getByRole('region', { name: first.question })).toBeVisible();
    const open = await page.locator('main').ariaSnapshot();
    expect(open).toContain(inSnapshot(first));
    expect(open).toContain('- region');
  });

  test('open and close on a click, and Tab goes from one question to the next', async ({ page }, testInfo) => {
    const [first, second] = ENTRIES;
    await questionOf(page, first).focus();
    await page.keyboard.press(tabKey(testInfo));
    await expect(questionOf(page, second)).toBeFocused();

    await questionOf(page, first).click();
    await expect(questionOf(page, first)).toHaveAttribute('aria-expanded', 'true');
    await expect(answerOf(page, first)).toBeVisible();

    await questionOf(page, first).click();
    await expect(questionOf(page, first)).toHaveAttribute('aria-expanded', 'false');
    await expect(answerOf(page, first)).toBeHidden();
  });

  // The browser reveals a fragment's target as it reveals a match of its find in page.
  test('open when the browser goes to a text in a closed one', async ({ page }) => {
    const entry = ENTRIES[ENTRIES.length - 1];
    // Another answer of the same category is open above it and closes, which would move the text.
    const above = ENTRIES[ENTRIES.length - 3];
    await questionOf(page, above).click();
    await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);
    await page.evaluate(() => window.scrollTo(0, 0));
    await expect(answerOf(page, entry)).not.toBeInViewport();

    const reached = await answerOf(page, entry).evaluate((text) => {
      text.id = 'found';
      window.location.hash = 'found';
      return text.getBoundingClientRect().top;
    });

    await expect(questionOf(page, entry)).toHaveAttribute('aria-expanded', 'true');
    await expect(questionOf(page, above)).toHaveAttribute('aria-expanded', 'false');
    await expect(answerOf(page, entry)).toBeVisible();
    await expect(answerOf(page, entry)).toBeInViewport({ ratio: 1 });
    await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);
    expect(await answerOf(page, entry).evaluate((text) => text.getBoundingClientRect().top)).toBe(reached);
  });

  // A text fragment searches the page as it is laid out, as find in page does; going to an id does not.
  for (const openedBefore of [false, true]) {
    test(`open when the browser searches for a text in a closed one (opened before: ${openedBefore})`, async ({ page }) => {
      const entry = ENTRIES[ENTRIES.length - 1];
      expect(entry.answer).toContain(PHRASE);
      if (openedBefore) {
        await questionOf(page, entry).click();
        await questionOf(page, entry).click();
        await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);
        await page.evaluate(() => window.scrollTo(0, 0));
      }

      await page.goto(`${app.origin}/faq#:~:text=${encodeURIComponent(PHRASE)}`);

      await expect(questionOf(page, entry)).toHaveAttribute('aria-expanded', 'true');
      await expect(answerOf(page, entry)).toBeInViewport({ ratio: 1 });
    });
  }

  test('slide open and closed, with the text there while the row closes', async ({ page }) => {
    const [first] = ENTRIES;
    /** Clicks the question, holds what moves in the middle of its way and returns what is there then. */
    const halfway = () =>
      questionOf(page, first).evaluate(async (button: HTMLElement, answer) => {
        const item = button.closest('h3')!.parentElement!;
        button.click();
        // React renders a click made by a script once the script lets go.
        await new Promise<void>((rendered) => queueMicrotask(rendered));
        const moving = item.getAnimations({ subtree: true });
        for (const animation of moving) {
          animation.pause();
          animation.currentTime = 100;
        }
        const text = [...item.querySelectorAll('div')].find((div) => div.textContent === answer && !div.children.length)!;
        const seen = { height: item.getBoundingClientRect().height, text: text.checkVisibility({ visibilityProperty: true }) };
        for (const animation of moving) animation.play();
        return seen;
      }, first.answer);
    const height = () =>
      questionOf(page, first).evaluate((button) => button.closest('h3')!.parentElement!.getBoundingClientRect().height);
    const moved = () => expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);

    const shut = await height();
    const opening = await halfway();
    await moved();
    const open = await height();
    const closing = await halfway();
    await moved();

    expect(open).toBeGreaterThan(shut + 20);
    for (const seen of [opening, closing]) {
      expect(seen.text).toBe(true);
      expect(seen.height).toBeGreaterThan(shut + 1);
      expect(seen.height).toBeLessThan(open - 1);
    }
    expect(await height()).toBe(shut);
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
  await page.getByRole('button', { name: 'EN, switch to Czech' }).click();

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
