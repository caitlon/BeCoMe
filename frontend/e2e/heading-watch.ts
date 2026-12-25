import { expect, type Page } from '@playwright/test';

declare global {
  interface Window {
    /** The page's heading and how many elements are hidden, one entry per change, looked at in each frame. */
    headingSeen: { text: string; opacity: number; top: number; hidden: number }[];
    /** Each heading as it came into the page, with the opacity it started from. */
    headingsAdded: { text: string; opacity: number }[];
  }
}

/** Signs the visitor out and follows the heading of the page from its first frame. */
export async function openPage(page: Page, url: string, language: 'en' | 'cs' = 'en') {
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
  await page.goto(url, { waitUntil: 'commit' });
}

/** Whether React holds the page. The heading tells: React marks the buttons above it while the page's code is still on its way. */
export const isHydrated = (page: Page) =>
  page.locator('h1').evaluate((h1) => Object.keys(h1).some((key) => key.startsWith('__reactFiber$')));

export const hydrated = (page: Page) => expect.poll(() => isHydrated(page), { timeout: 15_000 }).toBe(true);

export const seen = (page: Page, text: string) =>
  page.evaluate((wanted) => window.headingSeen.filter((entry) => entry.text.includes(wanted)), text);

/** Looks on for longer than an entrance takes, and for some frames: a busy machine can take seconds over one. */
export async function lookOn(page: Page) {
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
export const fadedIn = (page: Page) =>
  page.evaluate(() => window.headingsAdded.filter(({ opacity }) => opacity < 1).map(({ text }) => text));

/** Waits until the heading stands where its entrance ends. */
export const standsStill = (page: Page, text: string) =>
  expect.poll(async () => (await seen(page, text)).pop()?.opacity, { timeout: 15_000 }).toBe(1);
