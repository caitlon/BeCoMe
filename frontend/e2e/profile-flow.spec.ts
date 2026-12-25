import { test, expect, Page, BrowserContext } from '@playwright/test';
import { uniqueId, TEST_PASSWORD, registerUser, expectDialogOpened } from './helpers';

const NEW_PASSWORD = 'NewSecurePass99!';

test.describe.serial('Profile Page Flow', () => {
  let page: Page;
  let context: BrowserContext;
  const testEmail = `profile-${uniqueId()}@test.com`;

  test.beforeAll(async ({ browser }) => {
    context = await browser.newContext();
    page = await context.newPage();
    await page.addInitScript(() => {
      localStorage.setItem('become-language', 'en');
    });
  });

  test.afterAll(async () => {
    await page.close();
    await context.close();
  });

  test('register and navigate to profile', async () => {
    await registerUser(page, testEmail, 'Original', 'Name');

    // Navigate to profile via URL
    await page.goto('/profile');
    await expect(page.getByRole('heading', { name: 'Original Name' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(testEmail)).toBeVisible();
  });

  test('update first and last name', async () => {
    const firstNameInput = page.getByLabel('First Name');
    const lastNameInput = page.getByLabel('Last Name');

    await firstNameInput.clear();
    await firstNameInput.fill('Updated');

    await lastNameInput.clear();
    await lastNameInput.fill('Person');

    await page.getByRole('button', { name: 'Save Changes' }).click();

    // Toast confirms update
    await expect(page.getByText('Profile updated', { exact: true }).first()).toBeVisible({ timeout: 5000 });

    // Name should reflect in the heading
    await expect(page.getByRole('heading', { name: 'Updated Person' })).toBeVisible({ timeout: 5000 });
  });

  test('change password', async () => {
    await page.getByLabel('Current Password').fill(TEST_PASSWORD);
    await page.getByLabel('New Password', { exact: true }).fill(NEW_PASSWORD);
    await page.getByLabel('Confirm New Password').fill(NEW_PASSWORD);

    await page.getByRole('button', { name: 'Update Password' }).click();

    // Toast confirms password change
    await expect(page.getByText('Password updated', { exact: true }).first()).toBeVisible({ timeout: 5000 });
  });

  test('delete account redirects to home', async () => {
    // The password change above revoked the session, so log back in for a clean flow:
    // the deletion dialog loads the owned projects and needs a live session.
    await page.goto('/login');
    await page.getByPlaceholder('you@example.com').fill(testEmail);
    await page.getByPlaceholder('Enter your password').fill(NEW_PASSWORD);
    await page.getByRole('button', { name: /sign in/i }).click();
    // The revoked session sent this page to /login with /profile as the page to return to.
    // goto() on the same URL reloads, and Chromium and WebKit keep that history state, so
    // signing in lands on /profile there and on /projects in Firefox.
    await expect(page).toHaveURL(/\/(projects|profile)$/, { timeout: 15000 });

    await page.goto('/profile');

    // Click delete button in Danger Zone
    await page.getByRole('button', { name: 'Delete Account' }).click();

    // Confirmation modal appears
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('Delete Account?')).toBeVisible();

    // The password field appears once the dialog has loaded the owned projects, and the
    // confirm button stays disabled until it is filled. The password is the new one set above.
    await dialog.getByLabel('Current Password').fill(NEW_PASSWORD);

    // Confirm deletion
    const confirmButton = dialog.getByRole('button', { name: 'Delete My Account' });
    await expect(confirmButton).toBeEnabled();
    await confirmButton.click();

    // After erasure the user is logged out and returned to the public landing page.
    await expect(page).toHaveURL(/\/(login)?$/, { timeout: 10000 });
  });
});

test('the deletion dialog holds the longest project name in both languages', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => localStorage.setItem('become-language', 'en'));
  await registerUser(page, `profile-long-name-${uniqueId()}@test.com`);

  // One word as long as the form accepts: nothing in it offers a place to break the line.
  const name = 'W'.repeat(255);
  await page.getByRole('button', { name: 'Create Your First Project' }).click();
  const createDialog = page.getByRole('dialog');
  await createDialog.getByPlaceholder('Enter project name').fill(name);
  await createDialog.getByRole('button', { name: 'Create Project' }).click();
  await expect(createDialog).toBeHidden({ timeout: 10000 });

  for (const [language, open, confirm] of [
    ['en', 'Delete Account', 'Delete My Account'],
    ['cs', 'Smazat účet', 'Smazat můj účet'],
  ]) {
    await page.evaluate((value) => localStorage.setItem('become-language', value), language);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/profile');
    await page.getByRole('button', { name: open }).click();
    const dialog = page.getByRole('dialog');
    await expectDialogOpened(dialog);
    const shownName = dialog.getByText(name);

    for (const size of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
      await page.setViewportSize(size);
      await expect(shownName).toBeVisible();
      // The dialog does not scroll sideways, and the name is not cut inside its own box.
      for (const box of [dialog, shownName]) {
        expect(await box.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
      }
      const frame = await dialog.boundingBox();
      const button = await dialog.getByRole('button', { name: confirm }).boundingBox();
      expect(button!.x + button!.width).toBeLessThan(frame!.x + frame!.width);
    }

    // On a phone on its side the dialog is taller than the screen, so its content scrolls.
    await page.setViewportSize({ width: 844, height: 390 });
    await expect.poll(async () => (await dialog.boundingBox())?.height).toBeLessThanOrEqual(390);
    const confirmButton = dialog.getByRole('button', { name: confirm });
    await confirmButton.scrollIntoViewIfNeeded();
    await expect(confirmButton).toBeInViewport({ ratio: 1 });
  }
});
