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
      // The address changes while the old page is still on screen, so it alone does not show
      // that the page itself has arrived.
      await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible();
    }
  });

  // Pages load on demand, so a slow one can arrive while the button is down for the next click.
  test('a click held on the navbar while a page arrives still counts', async ({ page }) => {
    let deliverAbout = () => {};
    const aboutDelivered = new Promise<void>((resolve) => {
      deliverAbout = resolve;
    });
    await page.route('**/src/pages/About.tsx*', async (route) => {
      await aboutDelivered;
      await route.continue();
    });
    await page.goto('/');
    const nav = page.getByRole('navigation', { name: 'Main navigation' });

    await nav.getByRole('link', { name: /^About$/i }).click();
    await expect(page).toHaveURL('/about');
    await nav.getByRole('link', { name: /^FAQ$/i }).hover();
    await page.mouse.down();
    deliverAbout();
    await expect(page.getByRole('heading', { name: 'About BeCoMe', level: 1 })).toBeVisible();
    await page.mouse.up();

    await expect(page).toHaveURL('/faq');
    await expect(
      page.getByRole('heading', { name: 'Frequently Asked Questions', level: 1 })
    ).toBeVisible();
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
