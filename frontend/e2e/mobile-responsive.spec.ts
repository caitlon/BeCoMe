import { test, expect } from '@playwright/test';
import { uniqueId, registerUser } from './helpers';

test.describe('Mobile Responsive', () => {
  test('mobile shows tab layout on project detail', async ({ browser }) => {
    // Start with normal viewport for registration, then resize
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.addInitScript(() => localStorage.setItem('become-language', 'en'));

    const email = `mobile-tabs-${uniqueId()}@test.com`;
    await registerUser(page, email);

    // Create project at normal viewport
    const createBtn = page.getByRole('button', { name: /Create.*Project/i }).first();
    await expect(createBtn).toBeVisible({ timeout: 10000 });
    await createBtn.click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();

    const projectName = `Mobile Tabs ${Date.now()}`;
    await dialog.getByPlaceholder('Enter project name').fill(projectName);
    await dialog.getByLabel('Unit').fill('%');
    await dialog.getByRole('button', { name: 'Create Project' }).click();
    await expect(dialog).toBeHidden({ timeout: 10000 });

    // Navigate to project
    await page.getByRole('link', { name: projectName }).click();
    await expect(page).toHaveURL(/\/projects\//, { timeout: 10000 });

    // Now resize to mobile viewport
    await page.setViewportSize({ width: 375, height: 812 });

    // Mobile: tabs should be visible (lg:hidden shows Tabs component)
    const opinionsTab = page.getByRole('tab', { name: /opinions/i });
    const resultsTab = page.getByRole('tab', { name: /results/i });
    const teamTab = page.getByRole('tab', { name: /team/i });

    await expect(opinionsTab).toBeVisible({ timeout: 10000 });
    await expect(resultsTab).toBeVisible();
    await expect(teamTab).toBeVisible();

    // Switch between tabs, verifying each tab is selectable
    await resultsTab.click();
    await expect(resultsTab).toHaveAttribute('data-state', 'active', { timeout: 5000 });

    await teamTab.click();
    await expect(teamTab).toHaveAttribute('data-state', 'active', { timeout: 5000 });

    await opinionsTab.click();
    await expect(opinionsTab).toHaveAttribute('data-state', 'active', { timeout: 5000 });

    await page.close();
    await context.close();
  });

  test('the profile of a member fits a narrow screen with long words and values', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await page.addInitScript(() => localStorage.setItem('become-language', 'en'));

    await registerUser(page, `mobile-profile-${uniqueId()}@test.com`, 'Narrow', 'Wolfeschlegelsteinhausenbergerdorffwelch');
    await page.getByRole('button', { name: 'Create Your First Project' }).click();
    const createDialog = page.getByRole('dialog');
    const projectName = `Narrow ${Date.now()}`;
    await createDialog.getByPlaceholder('Enter project name').fill(projectName);
    await createDialog.getByLabel('Max').fill('9000000');
    await createDialog.getByLabel('Unit').fill('CZK');
    await createDialog.getByRole('button', { name: 'Create Project' }).click();
    await page.getByRole('link', { name: projectName }).click();

    await page.getByLabel('Position').first().fill('Donaudampfschifffahrtselektrizitaetenhauptbetriebswerkbauunterbeamte');
    await page.getByLabel('Lower (pessimistic)').first().fill('1500000');
    await page.getByLabel('Peak (most preferred)').first().fill('2500000');
    await page.getByLabel('Upper (optimistic)').first().fill('3500000');
    await page.getByRole('button', { name: 'Save Opinion' }).click();
    await expect(page.getByRole('button', { name: 'Update Opinion' })).toBeVisible({ timeout: 10000 });

    await page.setViewportSize({ width: 320, height: 700 });
    await page.getByRole('tab', { name: /team/i }).click();
    await page.getByRole('button', { name: /Narrow Wolfe/ }).click();

    const profile = page.getByRole('dialog');
    const cell = profile.getByRole('cell', { name: '3500000.00' });
    // One line of text and the padding of the cell: a number never breaks in the middle.
    expect((await cell.boundingBox())?.height).toBeLessThan(40);
    // Neither the dialog nor the box around the table scrolls sideways: the keyboard cannot reach
    // a scrolling box that holds nothing to focus.
    for (const box of [profile, profile.getByRole('table').locator('..')]) {
      expect(await box.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    }

    // On a phone on its side the profile is taller than the screen, so its content scrolls.
    await page.setViewportSize({ width: 700, height: 320 });
    await expect.poll(async () => (await profile.boundingBox())?.height).toBeLessThanOrEqual(320);
    await expect(profile.getByRole('heading')).toHaveCSS('text-align', 'center');
    await page.keyboard.press('End');
    await expect(profile.getByText('Joined', { exact: true })).toBeInViewport();

    await page.close();
    await context.close();
  });

  test('the reason why the example project takes no invitation fits a narrow screen', async ({ page }) => {
    await page.goto('/');
    await page.evaluate(() => localStorage.setItem('become-language', 'en'));
    await registerUser(page, `mobile-tooltip-${uniqueId()}@test.com`);
    await page.getByRole('button', { name: 'Create Your First Project' }).click();
    const projectName = `Tooltip ${Date.now()}`;
    await page.getByRole('dialog').getByPlaceholder('Enter project name').fill(projectName);
    await page.getByRole('dialog').getByRole('button', { name: 'Create Project' }).click();

    // The test database has no example project, so this one is answered as if it were.
    await page.route(/\/api\/v1\/projects\/[^/]+$/, async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), is_example: true } });
    });
    await page.getByRole('link', { name: projectName }).click();

    for (const [language, button, reason] of [
      ['en', 'Invite Experts', /^The example project already has/],
      ['cs', 'Pozvat experty', /^Ukázkový projekt už má/],
    ] as const) {
      await page.evaluate((value) => localStorage.setItem('become-language', value), language);
      await page.setViewportSize({ width: 390, height: 844 });
      await page.reload();
      await page.getByRole('button', { name: button }).focus();

      // The first match is the box on screen, the second its copy for a screen reader.
      const tooltip = page.getByText(reason).first();
      await expect(tooltip).toBeInViewport({ ratio: 1 });
      expect(await tooltip.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    }
  });

  test('mobile hamburger menu opens and closes', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 375, height: 812 },
    });
    const page = await context.newPage();
    await page.addInitScript(() => localStorage.setItem('become-language', 'en'));

    await page.goto('/');

    // Hamburger button should be visible on mobile
    const menuButton = page.getByRole('button', { name: 'Open menu' });
    await expect(menuButton).toBeVisible({ timeout: 10000 });
    expect(await menuButton.getAttribute('aria-expanded')).toBe('false');

    // Open menu
    await menuButton.click();

    // Menu should be expanded
    const closeButton = page.getByRole('button', { name: 'Close menu' });
    await expect(closeButton).toBeVisible({ timeout: 5000 });
    expect(await closeButton.getAttribute('aria-expanded')).toBe('true');

    // Escape closes menu
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible({ timeout: 5000 });

    await page.close();
    await context.close();
  });

  test('mobile menu closes when Back brings the previous page', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await page.addInitScript(() => localStorage.setItem('become-language', 'en'));
    await page.goto('/about');
    await page.getByRole('button', { name: 'Open menu' }).click();
    const menu = page.getByRole('region', { name: 'Mobile navigation' });
    await menu.getByRole('link', { name: 'FAQ' }).click();
    await expect(
      page.getByRole('heading', { name: 'Frequently Asked Questions', level: 1 })
    ).toBeVisible();
    await page.getByRole('button', { name: 'Open menu' }).click();
    await expect(menu).toBeVisible();

    await page.goBack();

    await expect(page.getByRole('heading', { name: 'About BeCoMe', level: 1 })).toBeVisible();
    await expect(menu).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible();
  });
});
