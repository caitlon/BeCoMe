import AxeBuilder from '@axe-core/playwright';
import { test, expect, type Locator, type Page } from '@playwright/test';

import { bestPaintedContrast, boxOf, paintedContrast, settled } from './contrast';

/**
 * A form with its errors and its strip on the page: axe, and the contrast of the red border and
 * icon as painted, which axe does not judge. Forced colours must keep both.
 */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
/** WCAG 1.4.11: what tells a state apart needs 3:1. */
const MARK = 3;
/** WCAG 2.5.8: a target is at least 24 by 24 px. */
const TARGET = 24;

/**
 * The forms that are sent empty, what their strip then says, and the field whose border is measured.
 */
const CHECK_ONE = "This form can't be sent yet. Check the field marked above.";
const checkMany = (fields: number) => `This form can't be sent yet. Check the ${fields} fields marked above.`;
const FORMS = [
  { path: '/login', button: 'Sign In', stopped: checkMany(2), marked: 'password' },
  { path: '/verify-email?token=x', button: 'Confirm email', stopped: CHECK_ONE, marked: 'password' },
  { path: '/register', button: 'Create Account', stopped: checkMany(5), marked: 'password' },
  { path: '/forgot-password', button: 'Send reset link', stopped: CHECK_ONE, marked: 'email' },
  { path: '/reset-password?token=x', button: 'Reset password', stopped: checkMany(2), marked: 'confirmPassword' },
];

async function openWithErrors(page: Page, theme: 'light' | 'dark', form = FORMS[0]) {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
  await page.goto(form.path);
  await page.getByRole('button', { name: form.button }).click();
  const strip = page.getByText(form.stopped);
  await expect(strip).toBeVisible();
  // The card fades in, and half-faded text has a contrast of its own.
  await page.waitForFunction(() =>
    [...document.querySelectorAll<HTMLElement>('main [style*="opacity"]')].every((el) => el.style.opacity === '1'),
  );
  return strip.locator('..');
}

/** The left border of a box against what lies outside it. */
async function expectBorder(page: Page, target: Locator, what: string) {
  await target.scrollIntoViewIfNeeded();
  await settled(target);
  const { left, midY } = await boxOf(target);
  expect(await paintedContrast(page, { x: left, y: midY }, { x: left - 4, y: midY }), what).toBeGreaterThanOrEqual(MARK);
}

/** The ring of a `CircleAlert` against the surface left of it: the best pixel across its left edge. */
async function expectIcon(page: Page, icon: Locator, what: string) {
  await icon.scrollIntoViewIfNeeded();
  await settled(icon);
  const { left, midY } = await boxOf(icon);
  const across = [0, 1, 2, 3].map((step) => ({ x: left + step, y: midY }));
  expect(await bestPaintedContrast(page, across, { x: left - 3, y: midY }), what).toBeGreaterThanOrEqual(MARK);
}

async function expectMarks(page: Page, strip: Locator, field = FORMS[0].marked) {
  // A field with the focus shows its ring where the border is read, and on a page with one field
  // that one has it.
  await page.locator(`#${field}`).blur();
  await expectBorder(page, page.locator(`#${field}`), 'border of the field');
  await expectBorder(page, strip, 'border of the strip');
  await expectIcon(page, page.locator(`div.relative:has(#${field}) > span svg`), 'icon in the field');
  await expectIcon(page, page.locator(`#${field}-error svg`), 'icon of the message');
  await expectIcon(page, strip.locator('svg'), 'icon of the strip');
}

/** The eye of the password field: its size, and that typed text ends before it. */
async function expectEye(page: Page, what: string) {
  const eye = page.locator('#password + button');
  await settled(eye);
  const button = (await eye.boundingBox())!;
  expect(button.width, `width of the eye, ${what}`).toBeGreaterThanOrEqual(TARGET);
  expect(button.height, `height of the eye, ${what}`).toBeGreaterThanOrEqual(TARGET);
  const textEnd = await page.locator('#password').evaluate((input) => {
    const style = getComputedStyle(input);
    return input.getBoundingClientRect().right - parseFloat(style.borderRightWidth) - parseFloat(style.paddingRight);
  });
  expect(textEnd, `end of the typed text, ${what}`).toBeLessThanOrEqual(button.x);
  return { button, textEnd };
}

for (const width of [1280, 390]) {
  test.describe(`WCAG Audit: the eye of a password field, ${width}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test('is a target of 24 px', async ({ page }) => {
      await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
      await page.goto('/login');

      await expectEye(page, 'no error');
    });

    test('is a target of 24 px, clear of the icon of an error', async ({ page }) => {
      await openWithErrors(page, 'light');

      const { button, textEnd } = await expectEye(page, 'with an error');

      const icon = (await page.locator('div:has(> #password) + span svg').boundingBox())!;
      expect(button.x - (icon.x + icon.width), 'gap between the icon and the eye').toBeGreaterThanOrEqual(4);
      expect(textEnd, 'end of the typed text against the icon').toBeLessThanOrEqual(icon.x);
    });
  });
}

for (const theme of ['light', 'dark'] as const) {
  for (const width of [1280, 390]) {
    test.describe(`WCAG Audit: a form with errors, ${theme} theme, ${width}px`, () => {
      test.use({ viewport: { width, height: 900 } });

      for (const form of FORMS) {
        test(`${form.path} has no violations, and its red border and icon stand out`, async ({ page }) => {
          const strip = await openWithErrors(page, theme, form);

          const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();

          expect(results.violations).toEqual([]);
          await expectMarks(page, strip, form.marked);
        });
      }
    });
  }

  // The marks are the shared components', so one form answers for them in forced colours.
  for (const system of ['light', 'dark'] as const) {
    test(`Forced colours, ${system} system, ${theme} theme: a form with errors keeps its border and icon`, async ({
      page,
    }) => {
      await page.emulateMedia({ forcedColors: 'active', colorScheme: system, reducedMotion: 'reduce' });

      const strip = await openWithErrors(page, theme);

      await expectMarks(page, strip);
    });
  }
}
