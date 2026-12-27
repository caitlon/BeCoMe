import { test, expect, type Browser, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';
import { contrastWithin, settled } from './contrast';

const PHONE = { width: 390, height: 844 };

const INVITATION = {
  id: 'invitation',
  project_id: 'project',
  project_name: 'Flood protection',
  project_description: null,
  project_scale_min: 0,
  project_scale_max: 100,
  project_scale_unit: '%',
  inviter_email: 'inviter-e2e@example.com',
  inviter_first_name: 'Iva',
  current_experts_count: 2,
  invited_at: '2026-01-01T00:00:00Z',
};

/** The projects page with a toast on it, raised by an invitation the server fails to decline. */
async function openToast(page: Page) {
  await mockApp(page, (route) => route.abort());
  await page.route('**/api/v1/projects?*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/invitations', (route) => route.fulfill({ json: [INVITATION] }));
  await page.goto('/projects');
  await page.getByRole('tab', { name: /Invitations/ }).click();
  await page.getByRole('button', { name: 'Decline' }).click();
  const toast = page.getByRole('region', { name: /Notifications/ }).getByRole('listitem');
  await expect(toast).toBeVisible();
  // The toast counts no time while the window is away, so a slow run does not lose it.
  await page.evaluate(() => window.dispatchEvent(new Event('blur')));
  return { toast, close: toast.getByRole('button', { name: 'Close' }) };
}

async function openPhone(browser: Browser, options = {}) {
  const context = await browser.newContext({ viewport: PHONE, hasTouch: true, ...options });
  return { context, page: await context.newPage() };
}

test('a toast shown before a dialog is closed over it, and the dialog stays', async ({ browser }) => {
  const { context, page } = await openPhone(browser);
  const { toast, close } = await openToast(page);
  // Not a tap: the toast may lie over the button, which is not what this test is about.
  await page.getByRole('button', { name: 'New Project' }).dispatchEvent('click');
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();

  await close.tap();

  await expect(toast).toHaveCount(0);
  await expect(dialog).toBeVisible();
  await context.close();
});

test('a toast on a phone leaves the header free', async ({ browser }) => {
  const { context, page } = await openPhone(browser);
  const { toast } = await openToast(page);

  await page.getByRole('button', { name: 'Open menu' }).tap();

  await expect(page.getByRole('button', { name: 'Close menu' })).toBeVisible();
  await expect(toast).toBeVisible();
  await context.close();
});

test('the room around a toast lets a press through', async ({ browser }) => {
  const { context, page } = await openPhone(browser);
  const { toast } = await openToast(page);
  // Waits until the toast has slid in.
  await toast.hover();

  const isPageBeside = await toast.evaluate((element) => {
    const { left, top } = element.getBoundingClientRect();
    const beside = document.elementFromPoint(left - 8, top + 8);
    return beside !== null && element.closest('[role="region"]')?.contains(beside) === false;
  });

  expect(isPageBeside).toBe(true);
  await context.close();
});

test('the close button of a toast shows where nothing can hover', async ({ browser, browserName }) => {
  test.skip(browserName === 'firefox', 'Playwright has no phone without a hover in Firefox');
  const { context, page } = await openPhone(browser, { isMobile: true });
  const { close } = await openToast(page);

  await expect(close).toHaveCSS('opacity', '1');
  await context.close();
});

for (const theme of ['light', 'dark'] as const) {
  test(`both lines of a red toast can be read in the ${theme} theme`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
    const { toast } = await openToast(page);
    await expect(page.locator('html')).toHaveClass(theme);
    await expect(toast).toHaveClass(/bg-destructive/);
    const lines = toast.locator('div > div');

    await expect(lines).toHaveCount(2);
    for (const line of await lines.all()) {
      await settled(line);
      expect(await contrastWithin(line, 'color'), await line.innerText()).toBeGreaterThanOrEqual(4.5);
    }
  });
}
