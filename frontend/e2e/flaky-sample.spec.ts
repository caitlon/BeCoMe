import { test, expect } from './fixtures/base';

test.describe('Sample', () => {
  test('passes only on a retry', async ({ page }, testInfo) => {
    await page.goto('/about');
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(
      testInfo.retry === 0 ? 'No such heading' : 'About BeCoMe',
    );
  });
});
