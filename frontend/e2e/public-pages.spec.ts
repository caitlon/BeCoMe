import { test, expect } from '@playwright/test';

test.describe('Public Pages', () => {
  test('landing page loads and shows hero', async ({ page }) => {
    await page.goto('/');

    await expect(
      page.getByRole('heading', { level: 1 })
    ).toContainText('Many expert opinions,');

    // Navigation bar, hero, call to action and footer share this label: scope to the hero
    await expect(
      page
        .locator('section', { has: page.getByRole('heading', { level: 1 }) })
        .getByRole('link', { name: 'Create Account' })
    ).toBeVisible();

    await expect(
      page.getByRole('heading', { name: /How It Works/i })
    ).toBeVisible();
  });

  test('the pages come over HTTP/1.1', async ({ page }) => {
    // Over HTTP/2 the dev server loses a module now and then, and the page stays blank
    // (vite.config.ts). Nothing else would show that the setting stopped working.
    await page.goto('/about');

    const protocol = await page.evaluate(() => performance.getEntriesByType('navigation')[0].toJSON().nextHopProtocol);
    expect(protocol).toBe('http/1.1');
  });

  test('about page loads', async ({ page }) => {
    await page.goto('/about');

    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.getByRole('main')).toBeVisible();
  });

  test('privacy page loads and states the licence position', async ({ page }) => {
    await page.goto('/privacy');

    await expect(page.getByRole('heading', { level: 1 })).toContainText('Privacy');
    await expect(page.getByRole('main')).toBeVisible();
    // the sentence the whole no-banner argument rests on
    await expect(page.getByRole('main')).toContainText('strictly necessary');
  });

  test('terms page loads', async ({ page }) => {
    await page.goto('/terms');

    await expect(page.getByRole('heading', { level: 1 })).toContainText('Terms of use');
    await expect(page.getByRole('main')).toBeVisible();
  });

  test('documentation page loads', async ({ page }) => {
    await page.goto('/docs');

    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.getByRole('main')).toBeVisible();
  });

  test('FAQ page loads', async ({ page }) => {
    await page.goto('/faq');

    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.getByRole('main')).toBeVisible();
  });

  for (const path of ['/', '/case-studies']) {
    test(`every case study card of ${path} lifts under the pointer without a delay`, async ({ page }) => {
      await page.goto(path);

      const cards = page.getByRole('main').getByRole('link').filter({ has: page.getByRole('heading') });
      await expect(cards).toHaveCount(3);
      for (const card of await cards.all()) {
        const box = card.locator('> div');
        await card.scrollIntoViewIfNeeded();
        await expect(card.locator('..')).toHaveCSS('opacity', '1');
        await expect(box).toHaveCSS('translate', 'none');
        const { width, height } = (await card.boundingBox())!;

        // The lower edge, which the lifted card leaves and its link does not.
        await card.hover({ position: { x: width / 2, y: height - 2 } });

        await expect(box).toHaveCSS('translate', '0px -4px');
        await expect(box).toHaveCSS('transition-delay', '0s');
        // The element around the link has the delay of the reveal, so it must not move.
        await expect(card.locator('..')).toHaveCSS('transform', 'none');
      }
    });
  }

  test('case studies page loads', async ({ page }) => {
    await page.goto('/case-studies');

    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.getByRole('main').getByRole('heading', { level: 2 }).first()).toBeVisible();
  });

  test('hero CTA links to register', async ({ page }) => {
    await page.goto('/');

    const cta = page
      .locator('section', { has: page.getByRole('heading', { level: 1 }) })
      .getByRole('link', { name: 'Create Account' });
    await expect(cta).toBeVisible({ timeout: 10000 });
    // The button waits its turn 20 px lower and then slides in. A click aimed at it before that
    // lands at the very edge of its final place.
    await expect(cta.locator('..')).toHaveCSS('transform', 'none', { timeout: 10000 });
    await cta.click();

    await expect(page).toHaveURL('/register', { timeout: 10000 });
  });

  test('Learn More links to about', async ({ page }) => {
    await page.goto('/');

    const link = page.getByRole('link', { name: /Learn more about the BeCoMe method/i });
    await expect(link).toBeVisible({ timeout: 10000 });
    await link.click();

    await expect(page).toHaveURL('/about', { timeout: 10000 });
  });

  test('404 page shows for invalid route', async ({ page }) => {
    await page.goto('/this-route-does-not-exist');

    await expect(
      page.getByRole('heading', { name: '404', level: 1 })
    ).toBeVisible();

    await expect(
      page.getByRole('link', { name: /Back to Home/i })
    ).toBeVisible();
  });
});
