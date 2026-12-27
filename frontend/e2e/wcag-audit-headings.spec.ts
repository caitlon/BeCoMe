import { test, expect } from '@playwright/test';

import { headingOrderViolations, PUBLIC_PAGES } from './axe';

// The signed-in pages are in `wcag-audit-signed-in.spec.ts`. Each test here looks for the first heading
// of its page before axe looks, so that an empty or a failed page cannot pass.

test.describe('Heading order: public pages', () => {
  test.beforeEach(async ({ page }) => {
    await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  });

  for (const { path, title } of PUBLIC_PAGES) {
    test(path, async ({ page }) => {
      await page.goto(path);
      await page.waitForLoadState('networkidle');

      await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible();

      expect(await headingOrderViolations(page)).toEqual([]);
    });
  }
});
