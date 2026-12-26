import { test, expect, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';

const WINDOWS = [
  { width: 320, height: 256 },
  { width: 844, height: 390 },
];

const LANGUAGES = [
  { language: 'en', counter: (step: number) => new RegExp(`^Step ${step} of \\d+$`), next: /^(Get Started|Next)$/ },
  { language: 'cs', counter: (step: number) => new RegExp(`^Krok ${step} z \\d+$`), next: /^(Začít|Další)$/ },
];

async function openTour(page: Page, language: string) {
  await mockApp(page, (route) => route.abort());
  await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
  await page.goto('/onboarding');
}

const visibleTitle = (page: Page) => page.locator('main :is(h1, h2)');

/** Waits for the parts of the step to come in: one that still waits sits below its place. The particles are empty. */
const cameIn = (page: Page) =>
  page.waitForFunction(() =>
    [...document.querySelectorAll<HTMLElement>('main [style*="opacity"]:not(:empty)')].every((el) => el.style.opacity === '1'),
  );

/** The title of a new step stands right under the bars, and the room kept for a focus follows them. */
async function expectLaidOut(page: Page, where: string) {
  const title = (await visibleTitle(page).boundingBox())!;
  const progress = (await page.locator('[data-tour-bar]').boundingBox())!;
  const bottom = (await page.getByRole('button', { name: /^(Previous|Předchozí)$/ }).locator('xpath=ancestor::*[contains(@class, "fixed")]').boundingBox())!;
  expect(title.y - (progress.y + progress.height), `${where}: title under the progress bar`).toBeLessThan(40);
  // One line of it: the welcome takes two at 320 px.
  expect(title.y + 32, `${where}: title above the bottom bar`).toBeLessThanOrEqual(bottom.y);
  const kept = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom));
  expect(kept - bottom.height, `${where}: room kept below a focus`).toBeGreaterThanOrEqual(4);
  expect(kept - bottom.height, `${where}: room kept below a focus`).toBeLessThan(20);
}

/** The strip of the window that nothing fixed lies over. */
const freeRoom = (page: Page) =>
  page.evaluate(() => {
    let top = 0;
    let bottom = window.innerHeight;
    for (const element of document.querySelectorAll('body *')) {
      if (getComputedStyle(element).position !== 'fixed' || !element.textContent?.trim()) continue;
      const box = element.getBoundingClientRect();
      if (box.height === 0 || box.right <= 0) continue;
      if (box.top < window.innerHeight / 2) top = Math.max(top, box.bottom);
      else bottom = Math.min(bottom, box.top);
    }
    return { top, bottom };
  });

/** Scrolls the last text of the step into view and tells where it lies. */
const lastTextOfStep = (page: Page) =>
  page.evaluate(() => {
    const walker = document.createTreeWalker(document.getElementById('main-content')!, NodeFilter.SHOW_TEXT);
    let last: Element | null = null;
    while (walker.nextNode()) {
      const parent = walker.currentNode.parentElement!;
      if (walker.currentNode.textContent?.trim() && !parent.closest('.sr-only, title')) last = parent;
    }
    last!.scrollIntoView({ block: 'end', behavior: 'instant' });
    return { bottom: last!.getBoundingClientRect().bottom, text: last!.textContent };
  });

const sidewaysOverflow = (page: Page) =>
  page.evaluate(() => {
    const main = document.getElementById('main-content')!;
    return {
      page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      step: main.scrollWidth - main.clientWidth,
    };
  });

for (const viewport of WINDOWS) {
  test.describe(`the tour in a window of ${viewport.width} x ${viewport.height}`, () => {
    test.use({ viewport, contextOptions: { reducedMotion: 'reduce' } });

    for (const { language, counter, next } of LANGUAGES) {
      test(`leaves room for every step and starts each at its top, ${language}`, async ({ page }) => {
        await openTour(page, language);
        const forward = page.getByRole('button', { name: next });

        for (let step = 1; ; step++) {
          const where = `step ${step}`;
          await expect(page.getByText(counter(step))).toBeVisible();
          await expect(visibleTitle(page)).toBeVisible();
          await cameIn(page);

          await expectLaidOut(page, where);
          const room = await freeRoom(page);
          expect(room.bottom - room.top, `${where}: free height`).toBeGreaterThanOrEqual(130);
          expect(await sidewaysOverflow(page), where).toEqual({ page: 0, step: 0 });

          // A paragraph can be taller than the room, so its end is what has to come into it.
          const last = await lastTextOfStep(page);
          const under = await freeRoom(page);
          expect(last.bottom, `${where}: end of "${last.text}"`).toBeGreaterThan(under.top);
          expect(last.bottom, `${where}: end of "${last.text}"`).toBeLessThanOrEqual(under.bottom + 1);

          if ((await forward.count()) === 0) break;
          await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
          const shown = await visibleTitle(page).innerText();
          await forward.click();
          await expect(visibleTitle(page)).not.toHaveText(shown);
          await expect.poll(() => page.evaluate(() => window.scrollY), `step ${step + 1}: scroll`).toBe(0);
        }
      });
    }
  });
}
