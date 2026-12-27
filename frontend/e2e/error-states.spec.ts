import { test, expect } from '@playwright/test';
import { uniqueId, registerUser, createProjectAndNavigate, submitOpinion } from './helpers';

test.describe('Error States', () => {
  test('shows validation error for invalid fuzzy number', async ({ page }) => {
    const email = `err-fuzzy-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Error', 'Tester');

    await createProjectAndNavigate(page, `Error Test ${Date.now()}`);

    // Fill opinion with invalid values: lower > peak
    await submitOpinion(page, 'Tester', ['80', '50', '90']);

    // The error stands at the bound that breaks the order.
    await expect(page.getByText('The lowest value must not be above the best guess')).toBeVisible({ timeout: 10000 });
  });

  test('shows error for empty project name', async ({ page }) => {
    const email = `err-name-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Empty', 'Name');

    // Open create project dialog
    await page.getByRole('button', { name: 'Create Your First Project' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();

    // Fill unit but leave name empty, then try to submit
    await dialog.getByLabel('Unit').fill('%');
    await dialog.getByRole('button', { name: 'Create Project' }).click();

    // Dialog should remain open (validation prevents submission)
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('Name is required')).toBeVisible({ timeout: 5000 });
  });

  test('shows validation errors for weak password', async ({ page }) => {
    await page.goto('/register');

    // Enter a weak password (too short, no special chars)
    const passwordField = page.getByPlaceholder('Min. 12 characters');
    await passwordField.fill('weak');
    await passwordField.blur();

    // Validation indicators should show requirements not met
    await expect(page.getByText(/12 characters/i).first()).toBeVisible({ timeout: 5000 });
  });

  test('redirects to login on expired session', async ({ page }) => {
    const email = `err-session-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Session', 'Test');

    // Simulate an expired session. The session lives in HttpOnly cookies now, so the
    // cookies must be cleared, since localStorage no longer holds the token.
    await page.context().clearCookies();
    await page.evaluate(() => {
      const lang = localStorage.getItem('become-language');
      localStorage.clear();
      if (lang) localStorage.setItem('become-language', lang);
    });

    // Navigate to a protected page
    await page.goto('/projects');

    // Should be redirected to login
    await expect(page).toHaveURL(/\/login/, { timeout: 10000 });
  });
});
