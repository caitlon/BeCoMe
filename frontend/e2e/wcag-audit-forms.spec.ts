import AxeBuilder from '@axe-core/playwright';
import { test, expect, type Page } from '@playwright/test';

import { contrastWithin, settled } from './contrast';
import { expectMarks, openSignedIn } from './form-helpers';

/**
 * A form with its errors and its strip on the page: axe, and the contrast of the red border and
 * icon as painted, which axe does not judge. Forced colours must keep both.
 */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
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

      await expectMarks(page, strip, FORMS[0].marked);
    });
  }
}

for (const theme of ['light', 'dark'] as const) {
  test(`WCAG Audit: the tour with a wrong estimate, ${theme} theme`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
    await openSignedIn(page, '/onboarding');
    await page.getByRole('button', { name: 'Go to step 4' }).click();
    // A text that is no number and a bound out of order: both kinds of message.
    await page.getByRole('textbox', { name: 'Lower Bound' }).fill('abc');
    await page.getByRole('textbox', { name: 'Upper Bound' }).fill('10');
    await page.keyboard.press('Tab');
    const alerts = page.getByRole('alert');
    await expect(alerts).toHaveCount(2);
    // The step fades in, and half-faded text has a contrast of its own.
    await page.waitForFunction(() =>
      [...document.querySelectorAll<HTMLElement>('main [style*="opacity"]:not(:empty)')].every((el) => el.style.opacity === '1'),
    );

    const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();

    expect(results.violations).toEqual([]);
    for (const alert of await alerts.all()) expect(await contrastWithin(alert, 'color')).toBeGreaterThanOrEqual(4.5);
  });
}
