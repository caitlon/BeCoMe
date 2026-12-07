import { test as base } from '@playwright/test';

const test = base.extend({
  page: async ({ page }, use) => {
    await page.addInitScript(() => {
      localStorage.setItem('become-language', 'en');
    });
    await use(page);
  },
});

export { test };
export { expect } from '@playwright/test';

// Planted on purpose to show that CI fails on it; removed before the merge.
export const plantedTypeError: number = "planted";
