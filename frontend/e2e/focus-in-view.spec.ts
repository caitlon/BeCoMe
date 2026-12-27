import { test, expect, type Locator, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';
import { tabKey } from './tab-key';

const WINDOWS = [
  { width: 1280, height: 620 },
  { width: 390, height: 667 },
  { width: 320, height: 256 },
];

/**
 * What lies over the control that has the focus, null when it is in sight, and undefined when the focus has left the
 * page. A few pixels at an edge do not count: Firefox leaves them.
 */
const coverOfFocus = (page: Page) =>
  page.evaluate(async () => {
    const focused = document.activeElement;
    if (!focused || focused === document.body) return undefined;
    const name = (element: Element) => element.outerHTML.slice(0, 200);
    let cover: string | null = null;
    // The scroll and the way in of the skip link may take some frames.
    for (let frame = 0; frame < 30; frame++) {
      await new Promise(requestAnimationFrame);
      const { left, width, top, height } = focused.getBoundingClientRect();
      const over = [0.2, 0.5, 0.8]
        .map((part) => document.elementFromPoint(left + width / 2, top + height * part))
        .find((hit) => !hit || !(hit.contains(focused) || focused.contains(hit)));
      if (over === undefined) return null;
      cover = `${name(focused)} under ${over ? name(over) : 'the edge of the window'}`;
    }
    return cover;
  });

const isFocused = (control: Locator) => control.evaluate((element) => element === document.activeElement);

/** Goes from one end of the page to the other and expects every control on the way to be in sight. */
async function expectAllInSight(page: Page, from: 'first' | 'last', key: string, where: string) {
  const controls = page.locator('a[href], button, input').filter({ visible: true });
  const end = from === 'first' ? controls.last() : controls.first();
  await controls[from]().focus();
  const covered: string[] = [];
  let atEnd = false;
  for (let press = 0; press < 80 && !atEnd; press++) {
    const cover = await coverOfFocus(page);
    if (cover) covered.push(cover);
    atEnd = await isFocused(end);
    if (!atEnd) await page.keyboard.press(key);
  }
  expect(atEnd, `${where}: the walk came to its end`).toBe(true);
  expect(covered, where).toEqual([]);
}

for (const viewport of WINDOWS) {
  test.describe(`what has the focus is in sight at ${viewport.width} px`, () => {
    test.use({ viewport, contextOptions: { reducedMotion: 'reduce' } });

    test('on a long page, forwards and backwards', async ({ page, browserName }, testInfo) => {
      // Firefox does not scroll to a control that is already partly in the window, and the FAQ has some 128 px tall.
      test.skip(browserName === 'firefox' && viewport.height === 256);
      const tab = tabKey(testInfo);
      await page.goto('/faq');
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();

      await expectAllInSight(page, 'first', tab, 'forwards');
      // Past its end the page begins again with the skip link, while it is still scrolled down.
      const skipLink = page.locator('.skip-to-content');
      const scrolledTo = await page.evaluate(() => window.scrollY);
      expect(scrolledTo).toBeGreaterThan(0);
      await expect(async () => {
        await page.keyboard.press(tab);
        expect(await isFocused(skipLink)).toBe(true);
      }).toPass();
      expect(await coverOfFocus(page)).toBeNull();
      expect(await page.evaluate(() => window.scrollY), 'the page stays where it was').toBe(scrolledTo);
      await expectAllInSight(page, 'last', `Shift+${tab}`, 'backwards');
    });

    test('on every step of the tour, forwards and backwards', async ({ page }, testInfo) => {
      const tab = tabKey(testInfo);
      const title = page.locator('main :is(h1:not(.sr-only), h2)');
      const next = page.getByRole('button', { name: /^(Get Started|Next)$/ });
      await mockApp(page, (route) => route.abort());
      await page.goto('/onboarding');

      for (let step = 1; ; step++) {
        await expect(page.getByText(new RegExp(`^Step ${step} of \\d+$`))).toBeVisible();
        await expectAllInSight(page, 'first', tab, `step ${step}`);
        await expectAllInSight(page, 'last', `Shift+${tab}`, `step ${step}, backwards`);

        if ((await next.count()) === 0) break;
        const shown = await title.innerText();
        await next.click();
        await expect(title).not.toHaveText(shown);
      }
    });
  });
}
