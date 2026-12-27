import { test, expect, BrowserContext, Page } from '@playwright/test';

import { PUBLIC_PAGES, settle, violationsOf } from './axe';

async function auditPage(page: Page) {
  await settle(page);
  return violationsOf(page);
}

test.describe('WCAG Audit: Public Pages', () => {
  for (const { name, path, title } of PUBLIC_PAGES) {
    test(`${name} has no WCAG violations`, async ({ page }) => {
      await page.goto(path);
      await page.waitForLoadState('networkidle');
      await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible();

      const violations = await auditPage(page);

      expect(violations).toEqual([]);
    });
  }
});

async function openInTheme(context: BrowserContext, theme: string, path: string) {
  const page = await context.newPage();
  await page.addInitScript((value) => {
    // `main.tsx` wires ThemeProvider with storageKey="become-theme"; seeding
    // `vite-ui-theme` left these audits running against the light theme.
    localStorage.setItem('become-theme', value);
  }, theme);
  await page.goto(path);
  await page.waitForLoadState('networkidle');
  return page;
}

test.describe('WCAG Audit: Dark Theme', () => {
  for (const { name, path, title } of PUBLIC_PAGES) {
    test(`${name} in dark theme has no WCAG violations`, async ({ browser }) => {
      const context = await browser.newContext();
      const page = await openInTheme(context, 'dark', path);
      await expect(page.locator('html')).toHaveClass('dark');
      await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible();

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
          expect(await violationsOf(page, '.bg-inverse')).toEqual([]);
        }

        await context.close();
      });
    }
  }
});

test.describe('WCAG Audit: Public Pages at a phone width', () => {
  test.use({ viewport: { width: 390, height: 844 }, contextOptions: { reducedMotion: 'reduce' } });

  for (const theme of ['light', 'dark'] as const) {
    test(`every public page in ${theme} theme has no WCAG violations`, async ({ page }) => {
      // Fourteen pages in one test, and the CI runner takes about twice the 13 s of a desktop.
      test.setTimeout(60_000);
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
      for (const { path, title } of PUBLIC_PAGES) {
        await page.goto(path);
        await expect(page.locator('html')).toHaveClass(theme);
        await expect.soft(page.getByRole('heading', { level: 1, name: title }), path).toBeVisible();

        expect.soft(await auditPage(page), path).toEqual([]);
      }
    });
  }
});
