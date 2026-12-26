import { test, expect } from '@playwright/test';
import {
  activateAccount,
  registerUser,
  submitRegistration,
  TEST_PASSWORD,
  uniqueId,
} from './helpers';

test.describe('Authentication Flows', () => {
  test('login page renders form with all fields', async ({ page }) => {
    await page.goto('/login');

    await expect(
      page.getByRole('heading', { name: /Welcome Back/i, level: 1 })
    ).toBeVisible();

    await expect(page.getByLabel(/^Email$/i)).toBeVisible();
    await expect(page.getByLabel(/^Password$/i)).toBeVisible();
    await expect(
      page.getByRole('button', { name: /Sign In/i })
    ).toBeVisible();
  });

  test('register page renders form with all fields', async ({ page }) => {
    await page.goto('/register');

    await expect(
      page.getByRole('heading', { name: /Create Account/i, level: 1 })
    ).toBeVisible();

    await expect(page.getByLabel(/Email/i)).toBeVisible();
    await expect(page.getByLabel(/First Name/i)).toBeVisible();
    await expect(
      page.getByRole('button', { name: /Create Account/i })
    ).toBeVisible();
  });

  test('login page has link to register', async ({ page }) => {
    await page.goto('/login');

    const registerLink = page.getByRole('link', { name: /Create one/i });
    await expect(registerLink).toBeVisible();

    await registerLink.click();
    await expect(page).toHaveURL('/register');
  });

  test('login form stays visible on empty submit', async ({ page }) => {
    await page.goto('/login');

    await page.getByRole('button', { name: /Sign In/i }).click();

    // The form's own rules stop the submit, and the form says at the field what is missing
    await expect(
      page.getByRole('heading', { name: /Welcome Back/i, level: 1 })
    ).toBeVisible();
    await expect(page.getByLabel(/^Email$/i)).toBeFocused();
    await expect(page.getByText('Email is required')).toBeVisible();
  });

  test('signing in reads the user from the login answer, with no session probe', async ({
    page,
  }) => {
    const email = `login-answer-${uniqueId()}@test.com`;
    await submitRegistration(page, email, 'Login', 'Answer');
    await activateAccount(page, email);

    // The anonymous probe of this page load must be over before requests are counted.
    const loginProbed = page.waitForResponse(
      (r) => r.url().includes('/api/v1/auth/refresh') && r.status() === 401
    );
    await page.goto('/login');
    await loginProbed;

    const requested: string[] = [];
    page.on('request', (request) => requested.push(new URL(request.url()).pathname));

    await page.getByPlaceholder('you@example.com').fill(email);
    await page.getByPlaceholder('Enter your password').fill(TEST_PASSWORD);
    await page.getByRole('button', { name: /sign in/i }).click();

    await expect(page).toHaveURL('/projects', { timeout: 15000 });
    await expect(
      page
        .getByRole('navigation', { name: 'Main navigation' })
        .getByRole('button', { name: /Login Answer/ })
    ).toBeVisible();

    expect(requested).toContain('/api/v1/auth/login');
    expect(requested).not.toContain('/api/v1/auth/me');
  });

  test('sign-in and registration pages follow the session', async ({ page }) => {
    const navigation = page.getByRole('navigation', { name: 'Main navigation' });
    await registerUser(page, `guest-route-${uniqueId()}@test.com`, 'Guest', 'Route');

    await page.goto('/login');
    await expect(page).toHaveURL('/projects');

    await page.goto('/register');
    await expect(page).toHaveURL('/projects');

    // Sign-out reloads `/`, and that page runs its own session probe; catch its refusal so it
    // cannot be mistaken for the one on the sign-in page below.
    const homeProbed = page.waitForResponse(
      (r) => r.url().includes('/api/v1/auth/refresh') && r.status() === 401
    );
    await navigation.getByRole('button', { name: /Guest Route/ }).click();
    await page.getByRole('menuitem', { name: 'Sign Out' }).click();
    await expect(page).toHaveURL('/');
    await homeProbed;

    // GuestRoute renders the page while auth is loading, so wait for this page's anonymous probe
    // to be refused before judging it.
    const loginProbed = page.waitForResponse(
      (r) => r.url().includes('/api/v1/auth/refresh') && r.status() === 401
    );
    await page.goto('/login');
    await loginProbed;
    await expect(page).toHaveURL('/login');
    await expect(
      page.getByRole('heading', { name: /Welcome Back/i, level: 1 })
    ).toBeVisible();
    await expect(navigation).not.toContainText('Guest Route');

    // Same wait as above: this page's anonymous probe must be refused before the page is judged.
    const registerProbed = page.waitForResponse(
      (r) => r.url().includes('/api/v1/auth/refresh') && r.status() === 401
    );
    await page.goto('/register');
    await registerProbed;
    await expect(page).toHaveURL('/register');
    await expect(
      page.getByRole('heading', { name: /Create Account/i, level: 1 })
    ).toBeVisible();
    await expect(navigation).not.toContainText('Guest Route');
  });
});
