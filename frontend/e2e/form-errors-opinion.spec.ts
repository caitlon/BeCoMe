import { test, expect, type Locator, type Page } from '@playwright/test';

import { estimate, openProject, position, save } from './opinion-page';

/**
 * What the opinion form says, and when, to a person at the keyboard, and that a number can be read
 * beside the icon of its error. Nothing needs the API.
 */

/**
 * From here on, keeps the description each control has at the moment the focus reaches it, which is
 * what a screen reader reads out with it.
 */
async function listenToTheFocus(page: Page) {
  await page.evaluate(() => {
    const heard: string[] = [];
    document.addEventListener('focusin', (event) => {
      const ids = (event.target as Element).getAttribute('aria-describedby')?.split(' ') ?? [];
      heard.push(ids.map((id) => document.getElementById(id)?.textContent).join(' '));
    });
    Object.assign(window, { heard });
  });
  return () => page.evaluate(() => (window as unknown as { heard: string[] }).heard);
}

/** The text of a field is all inside its box: nothing of it is scrolled out of sight. */
async function expectWhole(field: Locator) {
  expect(await field.evaluate((input) => input.scrollWidth - input.clientWidth)).toBeLessThanOrEqual(0);
}

// 1024 and 640px are where three columns are at their narrowest.
for (const width of [1280, 1024, 640, 320]) {
  test.describe(`The opinion form, ${width}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test('says what is missing, keeps a refusal above the button and saves once repaired', async ({ page }) => {
      let refused = true;
      let saves = 0;
      await openProject(page, {
        refusal: () => (refused ? { status: 422, code: 'values_out_of_range' } : null),
        onSave: () => saves++,
      });
      await save(page).focus();
      const heard = await listenToTheFocus(page);

      await page.keyboard.press('Enter');

      await expect(position(page)).toBeFocused();
      expect(await heard()).toEqual(['Enter your position to save']);
      await expect(page.getByText("This form can't be sent yet. Check the 4 fields marked above.")).toBeVisible();
      await expect(page.getByRole('alert')).toHaveCount(0);

      await page.keyboard.type('Director');
      await page.keyboard.press('Tab');
      await page.keyboard.type('200');
      await page.keyboard.press('Tab');
      await page.keyboard.type('300');
      await page.keyboard.press('Tab');
      await page.keyboard.type('400');
      await expect(page.getByText(/This form can't be sent yet/)).toHaveCount(0);
      await page.keyboard.press('Enter');

      const alert = page.getByRole('alert');
      await expect(alert).toHaveText(
        "Some values lie outside the project's scale. Reload the page to see the current scale.",
      );
      await expect(estimate(page, 'Upper')).toBeFocused();
      expect(saves).toBe(1);
      refused = false;

      await page.keyboard.press('ArrowUp');
      await expect(alert).toHaveCount(0);
      await page.keyboard.press('Enter');

      await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible();
      await expect(alert).toHaveCount(0);
      expect(saves).toBe(2);
    });

    test('shows the whole number beside the icon of its error', async ({ page }) => {
      await openProject(page);
      const lower = estimate(page, 'Lower');
      const peak = estimate(page, 'Peak');
      const upper = estimate(page, 'Upper');

      // Below the scale: the lower value is marked.
      await lower.fill('99.5');
      await peak.fill('99.5');
      await upper.fill('99.5');
      await position(page).fill('Director');
      await save(page).click();
      await expect(lower).toHaveAttribute('aria-invalid', 'true');
      for (const field of [lower, peak, upper]) await expectWhole(field);

      // Out of order and above the scale: the peak and the upper value are marked.
      await lower.fill('1234.75');
      await upper.fill('1234.75');
      await expect(peak).toHaveAttribute('aria-invalid', 'true');
      await expect(upper).toHaveAttribute('aria-invalid', 'true');
      for (const field of [lower, peak, upper]) await expectWhole(field);
    });
  });
}
