import AxeBuilder from '@axe-core/playwright';
import { test, expect, type Locator, type Page } from '@playwright/test';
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

const visibleTitle = (page: Page) => page.locator('main :is(h1:not(.sr-only), h2)');

/** Waits for the parts of the step to come in: one that still waits sits below its place. The particles are empty. */
const cameIn = (page: Page) =>
  page.waitForFunction(() =>
    [...document.querySelectorAll<HTMLElement>('main [style*="opacity"]:not(:empty)')].every((el) => el.style.opacity === '1'),
  );

/** The title of a new step stands right under the bars, and the room kept for a focus follows them. */
async function expectLaidOut(page: Page, where: string) {
  const title = (await visibleTitle(page).boundingBox())!;
  const progress = (await page.locator('[data-tour-bar]').boundingBox())!;
  const bottom = (await page.getByRole('navigation').last().boundingBox())!;
  expect(title.y - (progress.y + progress.height), `${where}: title under the progress bar`).toBeLessThan(24);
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

test.describe('the keys and the headings of the tour', () => {
  test.use({ viewport: { width: 1280, height: 720 }, contextOptions: { reducedMotion: 'reduce' } });

  const counter = LANGUAGES[0].counter;
  const spoken = (page: Page) => page.locator('main').getByRole('status');

  test('leaves the arrows and a used Escape to an open menu of the header', async ({ page }) => {
    await openTour(page, 'en');
    const menu = page.getByRole('menu');
    await page.getByRole('button', { name: 'Ada Tester' }).click();
    await expect(menu).toBeVisible();

    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Escape');

    await expect(menu).toBeHidden();
    await expect(page.getByText(counter(1))).toBeVisible();
    await expect(page).toHaveURL(/\/onboarding$/);

    await page.keyboard.press('Escape');

    await expect(page).toHaveURL(/\/projects$/);
  });

  test('leaves the arrows to the open phone menu, also with the focus on its button', async ({ page }) => {
    await page.setViewportSize({ width: 800, height: 600 });
    await openTour(page, 'en');
    await expect(page.getByText(counter(1))).toBeVisible();
    await page.getByRole('button', { name: 'Open menu' }).press('Enter');
    await expect(page.getByRole('region', { name: 'Mobile navigation' })).toBeVisible();

    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Escape');

    await expect(page.getByRole('region', { name: 'Mobile navigation' })).toHaveCount(0);
    await expect(page.getByText(counter(1))).toBeVisible();
    await expect(page).toHaveURL(/\/onboarding$/);
  });

  test('empties the spoken sentence when the language changes', async ({ page }) => {
    await openTour(page, 'en');
    await page.getByRole('button', { name: 'Get Started' }).click();
    await expect(spoken(page)).toHaveText(/^Step 2 of/);

    await page.getByRole('button', { name: 'EN, switch to Czech' }).click();

    await expect(page.getByText(LANGUAGES[1].counter(2))).toBeVisible();
    await expect(spoken(page)).toBeEmpty();

    await page.getByRole('button', { name: 'CS, přepnout na angličtinu' }).click();

    await expect(page.getByText(counter(2))).toBeVisible();
    await expect(spoken(page)).toBeEmpty();
  });

  test('says each new step once and never holds two headings of the first level', async ({ page }) => {
    await openTour(page, 'en');
    await expect(visibleTitle(page)).toHaveText('Welcome to BeCoMe');
    await expect(spoken(page)).toBeEmpty();
    await page.evaluate(() => {
      const region = document.querySelector('main output')!;
      const watched = window as unknown as { said: string[]; headings: number };
      watched.said = [];
      watched.headings = 1;
      new MutationObserver(() => watched.said.push(region.textContent!)).observe(region, {
        childList: true,
        characterData: true,
        subtree: true,
      });
      new MutationObserver(() => {
        watched.headings = Math.max(watched.headings, document.querySelectorAll('h1').length);
      }).observe(document.body, { childList: true, subtree: true });
    });
    // The step of the assistant joins the others once its part has loaded, so the total may grow.
    const expected = [
      /^Step 2 of [67]: Create a Project$/,
      /^Step 1 of [67]: Welcome to BeCoMe$/,
      /^Step 2 of [67]: Create a Project$/,
      /^Step 3 of [67]: Invite Experts$/,
    ];

    for (const [index, key] of ['ArrowRight', 'ArrowLeft', 'ArrowRight', 'ArrowRight'].entries()) {
      await page.keyboard.press(key);
      await expect(spoken(page)).toHaveText(expected[index]);
    }

    // A total that has grown empties the region first.
    const said = await page.evaluate(() => (window as unknown as { said: string[] }).said.filter(Boolean));
    expect(said).toEqual(expected.map((sentence) => expect.stringMatching(sentence)));
    expect(await page.evaluate(() => (window as unknown as { headings: number }).headings)).toBe(1);
  });

  test('has a heading of the first level and all its content in landmarks on every step', async ({ page }) => {
    await openTour(page, 'en');
    const forward = page.getByRole('button', { name: LANGUAGES[0].next });

    for (let step = 1; ; step++) {
      await expect(page.getByText(counter(step))).toBeVisible();
      await expect(visibleTitle(page)).toBeVisible();
      await cameIn(page);

      const { violations } = await new AxeBuilder({ page }).withRules(['page-has-heading-one', 'region']).analyze();
      expect(violations, `step ${step}`).toEqual([]);

      if ((await forward.count()) === 0) break;
      const shown = await visibleTitle(page).innerText();
      await forward.click();
      await expect(visibleTitle(page)).not.toHaveText(shown);
    }
  });
});

test.describe('a wrong estimate in the tour', () => {
  test.use({ viewport: { width: 1280, height: 720 }, contextOptions: { reducedMotion: 'reduce' } });

  const RULE = 'Values must satisfy: 0 ≤ Lower ≤ Peak ≤ Upper ≤ 100';
  const NOT_A_NUMBER = 'This is not a number. Enter one such as 12.5.';
  const THOUSANDS = 'A comma can stand for thousands or for decimals. Write 1234 or 1.234.';

  const fields = (page: Page) => ({
    lower: page.getByRole('textbox', { name: 'Lower Bound' }),
    peak: page.getByRole('textbox', { name: 'Peak' }),
    upper: page.getByRole('textbox', { name: 'Upper Bound' }),
  });

  async function openStep(page: Page) {
    await openTour(page, 'en');
    await page.getByRole('button', { name: 'Go to step 4' }).press('Enter');
    await expect(fields(page).lower).toBeVisible();
    await cameIn(page);
  }

  async function retype(page: Page, field: Locator, text: string) {
    await field.focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type(text);
  }

  async function expectMarked(page: Page, marked: readonly boolean[]) {
    const all = Object.values(fields(page));
    for (const [index, field] of all.entries()) {
      await expect(field).toHaveAttribute('aria-invalid', String(marked[index]));
    }
  }

  test('is told once when the field is left, and goes while it is repaired', async ({ page }) => {
    await openStep(page);
    const { lower, peak, upper } = fields(page);
    const alert = page.getByRole('alert');

    await expectMarked(page, [false, false, false]);
    for (const field of [lower, peak, upper]) await expect(field).toHaveAccessibleDescription(RULE);
    await expect(alert).toHaveCount(0);

    await retype(page, lower, '80');
    await expectMarked(page, [false, false, false]);
    await expect(alert).toHaveCount(0);
    await page.keyboard.press('Tab');

    await expectMarked(page, [true, false, false]);
    await expect(alert).toHaveCount(1);
    await expect(alert).toHaveText(RULE);
    await expect(page.getByText(RULE)).toHaveCount(1);
    for (const field of [lower, peak, upper]) await expect(field).toHaveAccessibleDescription(RULE);

    await retype(page, lower, '2');
    await expectMarked(page, [false, false, false]);
    await expect(alert).toHaveCount(0);

    await upper.focus();
    await page.keyboard.press('ControlOrMeta+a');
    for (const key of '100') {
      await page.keyboard.press(key);
      await expectMarked(page, [false, false, false]);
      await expect(alert).toHaveCount(0);
    }
    await expect(upper).toHaveValue('100');
  });

  test('says what is wrong with a text that is no number', async ({ page }) => {
    await openStep(page);
    const { lower, peak } = fields(page);
    const alert = page.getByRole('alert');

    await retype(page, lower, 'abc');
    await page.keyboard.press('Tab');

    await expectMarked(page, [true, false, false]);
    await expect(alert).toHaveCount(1);
    await expect(alert).toHaveText(NOT_A_NUMBER);
    await expect(lower).toHaveAccessibleDescription(`${NOT_A_NUMBER} ${RULE}`);
    await expect(peak).toHaveAccessibleDescription(RULE);

    await retype(page, lower, '1,234');
    await page.keyboard.press('Tab');

    await expect(alert).toHaveCount(1);
    await expect(alert).toHaveText(THOUSANDS);
    await expect(lower).toHaveAccessibleDescription(`${THOUSANDS} ${RULE}`);
  });

  test('lets Next be pressed from a wrong field', async ({ page }) => {
    await openStep(page);
    await retype(page, fields(page).lower, '80');

    await page.getByRole('button', { name: 'Next' }).click();

    await expect(page.getByText(/^Step 5 of \d+$/)).toBeVisible();
  });
});
