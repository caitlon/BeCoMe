import { test, expect, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';
import { contrastWithin } from './contrast';
import { tabKey } from './tab-key';

const SIZES = [
  { width: 320, height: 256 },
  { width: 390, height: 844 },
  { width: 844, height: 390 },
];
const NAMES = {
  en: { open: 'Open menu', close: 'Close menu', signOut: 'Sign Out' },
  cs: { open: 'Otevřít menu', close: 'Zavřít menu', signOut: 'Odhlásit se' },
};

async function openMenu(page: Page, { signedIn = true, language = 'en' as keyof typeof NAMES } = {}) {
  await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
  if (signedIn) await mockApp(page, (route) => route.abort());
  await page.goto('/about');
  await page.getByRole('button', { name: NAMES[language].open }).press('Enter');
  const menu = page.locator('#mobile-menu');
  await expect(menu).toHaveAttribute('style', /height: auto/);
  if (signedIn) await expect(menu.getByRole('button', { name: NAMES[language].signOut })).toBeVisible();
  return { menu, button: page.getByRole('button', { name: NAMES[language].close }) };
}

/** Where the focus is. A focus on nothing is the browser's own bar, which is free to take it. */
const focus = (page: Page) =>
  page.evaluate(async () => {
    // With reduced motion a change of style takes one more frame to reach the boxes.
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    const element = document.activeElement;
    if (!element || element === document.body) return { name: '', inHeader: true, onScreen: true };
    const { top, bottom, left, right } = element.getBoundingClientRect();
    return {
      name: element.textContent ?? '',
      inHeader: element.closest('nav[aria-label]') !== null,
      onScreen: top >= 0 && left >= 0 && bottom <= window.innerHeight && right <= window.innerWidth,
    };
  });

for (const size of SIZES) {
  for (const signedIn of [false, true]) {
    for (const language of ['en', 'cs'] as const) {
      const who = signedIn ? 'a signed-in user' : 'a visitor';
      test(`the whole menu is within reach at ${size.width}x${size.height} for ${who}, ${language}`, async ({ page }, testInfo) => {
        await page.setViewportSize(size);
        const { menu } = await openMenu(page, { signedIn, language });
        const last = menu.locator('a, button').last();
        const lastName = (await last.textContent())!;

        expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
        await menu.hover();
        await page.mouse.wheel(0, 2000);
        await expect(last).toBeInViewport({ ratio: 1 });
        await page.mouse.wheel(0, -2000);
        // A wheel scrolls after the call returns, and would undo the scroll that follows the focus.
        await expect.poll(() => menu.evaluate((element) => element.scrollTop)).toBe(0);

        const presses = 2 * (await page.locator('nav[aria-label]').locator('a:visible, button:visible').count()) + 2;
        for (const key of [tabKey(testInfo), `Shift+${tabKey(testInfo)}`]) {
          const reached = new Set<string>();
          for (let press = 0; press < presses; press++) {
            await page.keyboard.press(key);
            const { name, ...where } = await focus(page);
            expect(where, `${key} number ${press + 1}, on "${name}"`).toEqual({ inHeader: true, onScreen: true });
            if (name === lastName) await expect(last).toBeInViewport({ ratio: 1 });
            reached.add(name);
          }
          expect([...reached]).toContain(lastName);
        }
      });
    }
  }
}

test('Escape closes the menu and focuses its button', async ({ page }) => {
  await page.setViewportSize(SIZES[1]);
  const { menu } = await openMenu(page);
  await menu.getByRole('link').first().focus();

  await page.keyboard.press('Escape');

  await expect(menu).toHaveCount(0);
  await expect(page.getByRole('button', { name: NAMES.en.open })).toBeFocused();
});

test('the menu closes when the window grows to the wide layout', async ({ page }) => {
  await page.setViewportSize(SIZES[2]);
  const { menu } = await openMenu(page);

  await page.setViewportSize({ width: 1300, height: 800 });
  await expect(menu).toHaveCount(0);
  await page.setViewportSize(SIZES[2]);

  await expect(page.getByRole('button', { name: NAMES.en.open })).toHaveAttribute('aria-expanded', 'false');
});

test('the page behind the open menu stays where it was', async ({ page }, testInfo) => {
  await page.setViewportSize(SIZES[1]);
  await openMenu(page);
  await page.evaluate(() => window.scrollTo(0, 2000));
  const presses = await page.locator('nav[aria-label]').locator('a:visible, button:visible').count();

  for (let press = 0; press <= presses; press++) await page.keyboard.press(tabKey(testInfo));

  await focus(page);
  // WebKit moves the page by a few pixels of its own.
  expect(Math.abs((await page.evaluate(() => window.scrollY)) - 2000)).toBeLessThan(20);
});

test('a field of the page beside the open menu keeps the focus and its Tab', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1100, height: 900 });
  await page.goto('/forgot-password');
  await page.getByRole('button', { name: NAMES.en.open }).press('Enter');
  await page.keyboard.press(tabKey(testInfo));
  const field = page.getByRole('main').getByRole('textbox');

  await field.click();
  await expect(field).toBeFocused();
  await page.keyboard.press(tabKey(testInfo));

  await expect(page.getByRole('main').getByRole('button').first()).toBeFocused();
});

test('a press on a text of the page beside the open menu is where Tab goes on', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1100, height: 900 });
  await openMenu(page, { signedIn: false });
  const footer = page.getByRole('contentinfo');
  await footer.scrollIntoViewIfNeeded();
  await footer.getByRole('heading').last().click();

  await page.keyboard.press(tabKey(testInfo));

  await expect(footer.locator(':focus')).toHaveCount(1);
});

test('Sign Out under the pointer stays readable on the light page', async ({ page }) => {
  await page.setViewportSize(SIZES[1]);
  const { menu } = await openMenu(page);
  const signOut = menu.getByRole('button', { name: NAMES.en.signOut });

  await signOut.hover();

  expect(await contrastWithin(signOut, 'color')).toBeGreaterThanOrEqual(4.5);
});

test('the link of the current page gives the focus back to the button of the menu', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { menu } = await openMenu(page);

  await menu.getByRole('link', { name: 'About' }).press('Enter');

  await expect(menu).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Open menu' })).toBeFocused();
});

test('a link of the menu to another page takes the focus to its content', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { menu } = await openMenu(page);

  await menu.getByRole('link', { name: 'FAQ' }).press('Enter');

  await expect(page.getByRole('heading', { name: 'Frequently Asked Questions', level: 1 })).toBeVisible();
  await expect(menu).toHaveCount(0);
  await expect(page.locator('#main-content')).toBeFocused();
});

for (const [name, signedIn] of [['FAQ', true], ['Sign In', false], ['Create Account', false]] as const) {
  test(`"${name}" of the menu opened in a new tab gives the focus back to the button of the menu`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const { menu } = await openMenu(page, { signedIn });

    await menu.getByRole('link', { name }).click({ modifiers: ['ControlOrMeta'] });

    await expect(menu).toHaveCount(0);
    await expect(page).toHaveURL(/\/about$/);
    await expect(page.getByRole('button', { name: 'Open menu' })).toBeFocused();
  });
}
