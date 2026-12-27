import { test, expect, type Locator, type Page } from '@playwright/test';

import { mockApp } from './assistant-app';
import { boxOf, paintedContrast, settled } from './contrast';

/**
 * Windows high contrast, as Chromium emulates it. A button that waits is `aria-disabled` and keeps the focus: it
 * is drawn in the grey of the system, and the outline of the focus stays as strong as on any other button.
 */

const systemGrey = (page: Page) =>
  page.evaluate(() => {
    const probe = document.body.appendChild(document.createElement('i'));
    probe.style.color = 'GrayText';
    const { color } = getComputedStyle(probe);
    probe.remove();
    return color;
  });

async function expectGreyWithFocus(page: Page, button: Locator) {
  await expect(button).toHaveAttribute('aria-disabled', 'true');
  const grey = await systemGrey(page);
  await expect(button).toHaveCSS('color', grey);
  await expect(button).toHaveCSS('border-color', grey);
  await expect(button).toHaveCSS('opacity', '1');
  await expect(button).toBeFocused();
  await settled(button);
  const { left, midY } = await boxOf(button);
  expect(await paintedContrast(page, { x: left - 3, y: midY }, { x: left - 7, y: midY })).toBeGreaterThanOrEqual(3);
}

for (const system of ['light', 'dark'] as const) {
  test.describe(`Forced colours, a waiting button: ${system} system`, () => {
    test.beforeEach(async ({ page }) => {
      await page.emulateMedia({ forcedColors: 'active', colorScheme: system, reducedMotion: 'reduce' });
    });

    test('"Previous" on the first step of the tour', async ({ page }) => {
      await mockApp(page, (route) => route.abort());
      await page.goto('/onboarding');
      await expect(page.getByRole('button', { name: 'Get Started' })).not.toHaveCSS('color', await systemGrey(page));
      await page.getByRole('button', { name: 'Skip' }).focus();
      const previous = page.getByRole('button', { name: 'Previous' });
      await expect(async () => {
        await page.keyboard.press('Tab');
        await expect(previous).toBeFocused({ timeout: 50 });
      }).toPass();

      await expectGreyWithFocus(page, previous);
    });

    test('the button of a form that is being sent', async ({ page }) => {
      await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
      await page.route('**/api/v1/auth/forgot-password', () => {});
      await page.goto('/forgot-password');
      await page.getByRole('textbox').fill('ada@example.com');
      const send = page.locator('main button[type="submit"]');
      await page.keyboard.press('Tab');
      await expect(send).toBeFocused();
      await expect(send).not.toHaveCSS('color', await systemGrey(page));

      await page.keyboard.press('Enter');

      await expectGreyWithFocus(page, send);
    });
  });
}
