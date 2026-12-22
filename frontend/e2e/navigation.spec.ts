import { test, expect } from './fixtures/base';

test.describe('Navigation', () => {
  test('navbar links navigate to correct pages', async ({ page }) => {
    await page.goto('/');

    const nav = page.getByRole('navigation');
    const pages = [
      { link: /^About$/i, url: '/about', heading: 'About BeCoMe' },
      { link: /^Docs$/i, url: '/docs', heading: 'Documentation' },
      { link: /^FAQ$/i, url: '/faq', heading: 'Frequently Asked Questions' },
      { link: /Case Studies/i, url: '/case-studies', heading: 'Case Studies' },
    ];

    for (const { link, url, heading } of pages) {
      await nav.getByRole('link', { name: link }).click();
      await expect(page).toHaveURL(url);
      // The address changes while the old page, navbar included, is still on screen. A click
      // that is pressed on that navbar and released on the next one is no click at all, so
      // the next link waits for the new page.
      await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible();
    }
  });

  test('protected route redirects to login', async ({ page }) => {
    await page.goto('/projects');

    await expect(page).toHaveURL('/login');
    await expect(
      page.getByRole('heading', { name: /Welcome Back/i, level: 1 })
    ).toBeVisible();
  });

  test('footer links navigate correctly', async ({ page }) => {
    await page.goto('/');

    const footer = page.locator('footer');

    await footer.getByRole('link', { name: /^About$/i }).click();
    await expect(page).toHaveURL('/about');

    await page.goto('/');

    await footer.getByRole('link', { name: /Documentation/i }).click();
    await expect(page).toHaveURL('/docs');
  });
});
