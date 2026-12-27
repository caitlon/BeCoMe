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
      await page.keyboard.type('400');
      await page.keyboard.press('Tab');
      await page.keyboard.type('300');
      await expect(page.getByText(/This form can't be sent yet/)).toHaveCount(0);
      await page.keyboard.press('Enter');

      const alert = page.getByRole('alert');
      await expect(alert).toHaveText(
        "Some values lie outside the project's scale. Reload the page to see the current scale.",
      );
      await expect(estimate(page, 'Best guess')).toBeFocused();
      expect(saves).toBe(1);
      refused = false;

      // 300 becomes 301.
      await page.keyboard.press('Backspace');
      await page.keyboard.type('1');
      await expect(alert).toHaveCount(0);
      await page.keyboard.press('Enter');

      await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible();
      await expect(alert).toHaveCount(0);
      expect(saves).toBe(2);
    });

    test('shows the whole number beside the icon of its error', async ({ page }) => {
      await openProject(page);
      const lower = estimate(page, 'Lowest');
      const peak = estimate(page, 'Best guess');
      const upper = estimate(page, 'Highest');

      // All three below the scale.
      await lower.fill('99.5');
      await peak.fill('99.5');
      await upper.fill('99.5');
      await position(page).fill('Director');
      await save(page).click();
      for (const field of [lower, peak, upper]) await expect(field).toHaveAttribute('aria-invalid', 'true');
      for (const field of [lower, peak, upper]) await expectWhole(field);

      // The lowest and the highest value above the scale, the best guess still below it.
      await lower.fill('1234.75');
      await upper.fill('1234.75');
      for (const field of [lower, peak, upper]) await expect(field).toHaveAttribute('aria-invalid', 'true');
      for (const field of [lower, peak, upper]) await expectWhole(field);
    });
  });
}

test.describe('What is typed into an estimate and is no number', () => {
  const NOT_A_NUMBER = 'This is not a number. Enter one such as 12.5.';

  test('is named once the field is left, and the opinion is saved once corrected', async ({ page }) => {
    let saves = 0;
    await openProject(page, { onSave: () => saves++ });
    const lower = estimate(page, 'Lowest');

    await position(page).fill('Director');
    await page.keyboard.press('Tab');
    await page.keyboard.type('-');
    await expect(lower).toHaveAttribute('aria-invalid', 'false');
    await page.keyboard.press('Tab');

    await expect(lower).toHaveAccessibleDescription(`${NOT_A_NUMBER} Range: 100-1000 m`);

    await lower.press('ControlOrMeta+a');
    await page.keyboard.press('Backspace');
    await expect(lower).toHaveAccessibleDescription('Enter a number Range: 100-1000 m');
    // With a decimal point, as the example of the message has it.
    await page.keyboard.type('125.5');
    await expect(lower).toHaveAttribute('aria-invalid', 'false');

    const peak = estimate(page, 'Best guess');
    await peak.focus();
    await page.keyboard.type('1e');
    await page.keyboard.press('Tab');
    await expect(peak).toHaveAccessibleDescription(`${NOT_A_NUMBER} Range: 100-1000 m`);

    await estimate(page, 'Highest').focus();
    await page.keyboard.type('400');
    await peak.focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type('300');
    await page.keyboard.press('Enter');

    await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible();
    expect(saves).toBe(1);
  });

  test('is gone from the field once the opinion is deleted', async ({ page }) => {
    await openProject(page, { saved: true });
    const lower = estimate(page, 'Lowest');
    await lower.press('ControlOrMeta+a');
    await page.keyboard.press('Backspace');
    await page.keyboard.type('-');
    await expect(lower).toHaveValue('-');

    // By keyboard: the error that appears as the field is left moves the link under a pointer.
    await page.getByRole('button', { name: 'Delete my opinion' }).press('Enter');
    await page.getByRole('button', { name: 'Delete opinion' }).press('Enter');
    await expect(save(page)).toBeVisible();

    await expect(lower).toHaveValue('');
  });
});

test.describe('The order of the three values', () => {
  test('is told at the field that breaks it, and the repaired opinion is saved, by keyboard', async ({ page }) => {
    let saves = 0;
    await openProject(page, { onSave: () => saves++ });
    const lower = estimate(page, 'Lowest');
    const peak = estimate(page, 'Best guess');
    const upper = estimate(page, 'Highest');

    await position(page).focus();
    await page.keyboard.type('Director');
    await page.keyboard.press('Tab');
    await page.keyboard.type('500');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    await page.keyboard.type('300');
    await page.keyboard.press('Tab');

    await expect(lower).toHaveAccessibleDescription('The lowest value must not be above the best guess Range: 100-1000 m');
    await expect(peak).toHaveAttribute('aria-invalid', 'false');

    await lower.focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type('200');
    await expect(lower).toHaveAttribute('aria-invalid', 'false');
    await upper.focus();
    await page.keyboard.type('250');
    await page.keyboard.press('Tab');

    await expect(upper).toHaveAccessibleDescription('The highest value must not be below the best guess Range: 100-1000 m');
    await expect(lower).toHaveAttribute('aria-invalid', 'false');
    await expect(peak).toHaveAttribute('aria-invalid', 'false');

    await upper.focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type('400');
    await expect(upper).toHaveAttribute('aria-invalid', 'false');
    await page.keyboard.press('Enter');

    await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible();
    expect(saves).toBe(1);
  });
});
