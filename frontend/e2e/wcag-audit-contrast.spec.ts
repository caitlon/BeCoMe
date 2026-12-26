import { test, expect, type Locator } from '@playwright/test';

import { contrastWithin, contrastAround, settled } from './contrast';
import { createProjectAndNavigate, registerUser, uniqueId } from './helpers';

/**
 * The contrast axe does not measure: borders and marks at 3:1 (WCAG 1.4.11), and small text in states axe
 * does not visit. Every ratio comes from the colours the browser computed, over the surfaces really there.
 */

const MARK = 3;
const TEXT = 4.5;

async function expectBorder(control: Locator) {
  await settled(control);
  await expect(control).toHaveCSS('border-top-width', '1px');
  expect(await contrastWithin(control, 'borderTopColor'), 'border against the inside').toBeGreaterThanOrEqual(MARK);
  expect(await contrastAround(control, 'borderTopColor'), 'border against the outside').toBeGreaterThanOrEqual(MARK);
}

async function expectText(text: Locator) {
  await settled(text);
  expect(await contrastWithin(text, 'color')).toBeGreaterThanOrEqual(TEXT);
}

for (const theme of ['light', 'dark'] as const) {
  test.describe(`Contrast: ${theme} theme`, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
    });

    test('the fields, the error and the met requirement of the registration', async ({ page }) => {
      await page.goto('/register');
      await expect(page.locator('html')).toHaveClass(theme);
      const email = page.getByPlaceholder('you@example.com');
      await expectBorder(email);

      await email.fill('no-address');
      await email.blur();
      await expectText(page.getByRole('alert').first());

      await page.getByPlaceholder('Min. 12 characters').fill('Long enough 1');
      await expectText(page.locator('main .text-success').first());
    });

    test('fields and outline buttons on a dialog and on a card', async ({ page }) => {
      await registerUser(page, `contrast-${theme}-${uniqueId()}@test.com`);
      await page.getByRole('button', { name: 'Create Your First Project' }).click();
      const dialog = page.getByRole('dialog');
      await expectBorder(dialog.getByPlaceholder('Enter project name'));
      await expectBorder(dialog.getByRole('textbox', { name: 'Description' }));
      await expectBorder(dialog.getByRole('button', { name: 'Cancel' }));
      await page.keyboard.press('Escape');

      await createProjectAndNavigate(page, 'Contrast');
      await expectBorder(page.getByLabel('Position').first());
    });

    test('the note over the drawing of the tour when its three values do not fit', async ({ page }) => {
      await registerUser(page, `contrast-tour-${theme}-${uniqueId()}@test.com`);
      await page.goto('/onboarding');
      await page.getByRole('button', { name: 'Go to step 4' }).click();
      const note = page.getByText('Your triangle will appear here');
      await page.locator('main input[type="number"]').first().fill('99');
      await expect(note).toBeVisible();
      // The step fades in from JavaScript, which `settled` does not see
      await expect.poll(() => contrastWithin(note, 'color')).toBeGreaterThanOrEqual(TEXT);
    });

    test('the outline button on the band of the about page', async ({ page }) => {
      await page.goto('/about');
      await expectBorder(page.locator('.bg-inverse').getByRole('link').last());
    });
  });
}
