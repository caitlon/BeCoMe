import AxeBuilder from '@axe-core/playwright';
import { BrowserContext, Page } from '@playwright/test';

import { test, expect } from './fixtures/base';
import { registerUser, uniqueId } from './helpers';

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];

// The parts of a page fade in, some only once they are in view, and half-faded text has a contrast
// of its own. So the audit scrolls through the page first and waits for the last fade to end.
async function settle(page: Page) {
  await page.evaluate(async () => {
    for (let y = 0; y < document.body.scrollHeight; y += window.innerHeight / 2) {
      window.scrollTo(0, y);
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
  });
  await page.waitForFunction(() =>
    [...document.querySelectorAll<HTMLElement>('main [style*="opacity"]')].every((el) => el.style.opacity === '1'),
  );
}

async function auditPage(page: Page) {
  await settle(page);
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  return results.violations;
}

test.describe('WCAG Audit: Public Pages', () => {
  test('landing page has no WCAG violations', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('about page has no WCAG violations', async ({ page }) => {
    await page.goto('/about');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('docs page has no WCAG violations', async ({ page }) => {
    await page.goto('/docs');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('FAQ page has no WCAG violations', async ({ page }) => {
    await page.goto('/faq');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('Privacy page has no WCAG violations', async ({ page }) => {
    await page.goto('/privacy');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('Terms page has no WCAG violations', async ({ page }) => {
    await page.goto('/terms');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('case studies page has no WCAG violations', async ({ page }) => {
    await page.goto('/case-studies');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('case study detail page has no WCAG violations', async ({ page }) => {
    await page.goto('/case-study/budget');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('login page has no WCAG violations', async ({ page }) => {
    await page.goto('/login');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('register page has no WCAG violations', async ({ page }) => {
    await page.goto('/register');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });

  test('404 page has no WCAG violations', async ({ page }) => {
    await page.goto('/nonexistent-route');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);
  });
});

async function openInTheme(context: BrowserContext, theme: string, path: string) {
  const page = await context.newPage();
  await page.addInitScript((value) => {
    localStorage.setItem('become-language', 'en');
    // `main.tsx` wires ThemeProvider with storageKey="become-theme"; seeding
    // `vite-ui-theme` left these audits running against the light theme.
    localStorage.setItem('become-theme', value);
  }, theme);
  await page.goto(path);
  await page.waitForLoadState('networkidle');
  return page;
}

test.describe('WCAG Audit: Dark Theme', () => {
  for (const { name, path } of [
    { name: 'landing page', path: '/' },
    { name: 'about page', path: '/about' },
    { name: 'FAQ page', path: '/faq' },
    { name: 'case study detail page', path: '/case-study/budget' },
    { name: 'login page', path: '/login' },
  ]) {
    test(`${name} in dark theme has no WCAG violations`, async ({ browser }) => {
      const context = await browser.newContext();
      const page = await openInTheme(context, 'dark', path);

      const violations = await auditPage(page);

      expect(violations).toEqual([]);

      await context.close();
    });
  }
});

test.describe('WCAG Audit: Inverse Band', () => {
  for (const { theme, background } of [
    { theme: 'light', background: 'rgb(0, 0, 0)' },
    { theme: 'dark', background: 'rgb(38, 38, 38)' },
  ]) {
    for (const { path, buttons } of [
      { path: '/', buttons: 1 },
      { path: '/about', buttons: 2 },
      { path: '/faq', buttons: 2 },
      { path: '/case-study/budget', buttons: 0 },
    ]) {
      test(`${path} in ${theme} theme keeps its band dark and its buttons readable`, async ({ browser }) => {
        const context = await browser.newContext();
        const page = await openInTheme(context, theme, path);
        await settle(page);

        const band = page.locator('.bg-inverse');
        await expect(band).toHaveCSS('background-color', background);
        await expect(band.getByRole('link')).toHaveCount(buttons);
        for (const button of await band.getByRole('link').all()) {
          await button.hover();
          await page.waitForFunction(() => document.getAnimations().every((a) => a.playState === 'finished'));
          const results = await new AxeBuilder({ page }).include('.bg-inverse').withTags(WCAG_TAGS).analyze();
          expect(results.violations).toEqual([]);
        }

        await context.close();
      });
    }
  }
});

test.describe('WCAG Audit: Authenticated Pages', () => {
  test('projects page has no WCAG violations', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.addInitScript(() =>
      localStorage.setItem('become-language', 'en'),
    );

    const email = `wcag-projects-${uniqueId()}@test.com`;
    await registerUser(page, email, 'WCAG', 'Tester');

    await page.goto('/projects');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);

    await page.close();
    await context.close();
  });

  test('onboarding page has no WCAG violations', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.addInitScript(() =>
      localStorage.setItem('become-language', 'en'),
    );

    const email = `wcag-onboarding-${uniqueId()}@test.com`;
    await registerUser(page, email, 'WCAG', 'Tester');

    await page.goto('/onboarding');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);

    await page.close();
    await context.close();
  });

  test('profile page has no WCAG violations', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.addInitScript(() =>
      localStorage.setItem('become-language', 'en'),
    );

    const email = `wcag-profile-${uniqueId()}@test.com`;
    await registerUser(page, email, 'WCAG', 'Tester');

    await page.goto('/profile');
    await page.waitForLoadState('networkidle');

    const violations = await auditPage(page);

    expect(violations).toEqual([]);

    await page.close();
    await context.close();
  });
});
