import { test, expect, type Page } from '@playwright/test';

import { faded, violationsOf } from './axe';
import { bestPaintedContrast, boxOf, settled } from './contrast';
import { estimate, openProject, save } from './opinion-page';

/**
 * The opinion form with its errors and its strip on the page: axe, and in forced colours the
 * border and the icon of a number field.
 */

/** WCAG 1.4.11: what tells a state apart needs 3:1. */
const MARK = 3;

async function openWithErrors(page: Page, theme: 'light' | 'dark') {
  await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
  await openProject(page);
  await save(page).click();
  await expect(page.getByText("This form can't be sent yet. Check the 4 fields marked above.")).toBeVisible();
  await faded(page);
}

for (const theme of ['light', 'dark'] as const) {
  for (const width of [1280, 320]) {
    test.describe(`WCAG Audit: the opinion form with errors, ${theme} theme, ${width}px`, () => {
      test.use({ viewport: { width, height: 900 } });

      test('has no violations', async ({ page }) => {
        await openWithErrors(page, theme);

        expect(await violationsOf(page)).toEqual([]);
      });
    });
  }

  test(`Forced colours, ${theme} system: a number field with an error keeps its border and icon`, async ({ page }) => {
    await page.emulateMedia({ forcedColors: 'active', colorScheme: theme, reducedMotion: 'reduce' });
    await openWithErrors(page, theme);
    // The first field has the focus and its ring, so a number field shows the border alone.
    const field = estimate(page, 'Highest');
    const icon = field.locator('+ span svg');
    await field.scrollIntoViewIfNeeded();
    await settled(icon);

    for (const [mark, box] of [['border', await boxOf(field)], ['icon', await boxOf(icon)]] as const) {
      // The best pixel across the left edge of the border, or of the ring of the icon.
      const across = [0, 1, 2, 3].map((step) => ({ x: box.left + step, y: box.midY }));
      const outside = { x: box.left - 3, y: box.midY };
      expect(await bestPaintedContrast(page, across, outside), mark).toBeGreaterThanOrEqual(MARK);
    }
  });
}
