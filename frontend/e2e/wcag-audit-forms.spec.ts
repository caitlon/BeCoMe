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

async function openWithErrors(page: Page, theme: 'light' | 'dark') {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
  await page.goto('/login');
  await page.getByRole('button', { name: 'Sign In' }).click();
  const strip = page.getByText("This form can't be sent yet. Check the 2 fields marked above.");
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

async function expectMarks(page: Page, strip: Locator) {
  // The first field has the focus and its ring, so the second one shows the border alone.
  await expectBorder(page, page.locator('#password'), 'border of the field');
  await expectBorder(page, strip, 'border of the strip');
  await expectIcon(page, page.locator('div:has(> #password) + span svg'), 'icon in the field');
  await expectIcon(page, page.locator('#password-error svg'), 'icon of the message');
  await expectIcon(page, strip.locator('svg'), 'icon of the strip');
}

for (const theme of ['light', 'dark'] as const) {
  for (const width of [1280, 390]) {
    test.describe(`WCAG Audit: a form with errors, ${theme} theme, ${width}px`, () => {
      test.use({ viewport: { width, height: 900 } });

      test('has no violations, and its red border and icon stand out', async ({ page }) => {
        const strip = await openWithErrors(page, theme);

        const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();

        expect(results.violations).toEqual([]);
        await expectMarks(page, strip);
      });
    });
  }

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
