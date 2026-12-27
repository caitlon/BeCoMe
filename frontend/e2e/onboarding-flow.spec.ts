import { test, expect } from '@playwright/test';
import { uniqueId, registerUser } from './helpers';

test.describe('Onboarding Flow', () => {
  test('navigate through all 6 steps and finish', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();

    const email = `onboard-full-${uniqueId()}@test.com`;
    await registerUser(page, email);

    await page.goto('/onboarding');

    // Step 1: Welcome, click "Get Started"
    await expect(page.getByText('Step 1 of 6', { exact: true })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('Welcome to BeCoMe', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /get started/i }).click();

    // Step 2: Create Project
    await expect(page.getByText('Step 2 of 6', { exact: true })).toBeVisible({ timeout: 5000 });
    await expect(page.getByText('Create a Project', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /next/i }).click();

    // Step 3: Invite Experts
    await expect(page.getByText('Step 3 of 6', { exact: true })).toBeVisible({ timeout: 5000 });
    await expect(page.getByText('Invite Experts', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /next/i }).click();

    // Step 4: Enter Opinion
    await expect(page.getByText('Step 4 of 6', { exact: true })).toBeVisible({ timeout: 5000 });
    await expect(page.getByText('Enter Your Opinion', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /next/i }).click();

    // Step 5: View Results
    await expect(page.getByText('Step 5 of 6', { exact: true })).toBeVisible({ timeout: 5000 });
    await expect(page.getByText('View Results', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /next/i }).click();

    // Step 6: Complete, click "Go to Projects"
    await expect(page.getByText('Step 6 of 6', { exact: true })).toBeVisible({ timeout: 5000 });
    await expect(page.getByText("You're Ready!", { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /go to projects/i }).click();

    // Redirected to projects page
    await expect(page).toHaveURL('/projects', { timeout: 10000 });

    await page.close();
    await context.close();
  });

  test('previous button navigates back', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();

    const email = `onboard-prev-${uniqueId()}@test.com`;
    await registerUser(page, email);

    await page.goto('/onboarding');

    // Go to step 2
    await expect(page.getByText('Step 1 of 6', { exact: true })).toBeVisible({ timeout: 10000 });
    await page.getByRole('button', { name: /get started/i }).click();
    await expect(page.getByText('Step 2 of 6', { exact: true })).toBeVisible({ timeout: 5000 });

    // Go back to step 1
    await page.getByRole('button', { name: /previous/i }).click();
    await expect(page.getByText('Step 1 of 6', { exact: true })).toBeVisible({ timeout: 5000 });
    await expect(page.getByText('Welcome to BeCoMe', { exact: true })).toBeVisible();

    await page.close();
    await context.close();
  });

  test('skip button exits to projects', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();

    const email = `onboard-skip-${uniqueId()}@test.com`;
    await registerUser(page, email);

    await page.goto('/onboarding');
    await expect(page.getByText('Step 1 of 6', { exact: true })).toBeVisible({ timeout: 10000 });

    // Click "Skip tour"
    await page.getByRole('button', { name: /skip/i }).click();

    // Redirected to projects
    await expect(page).toHaveURL('/projects', { timeout: 10000 });

    await page.close();
    await context.close();
  });

  test('ArrowRight/Left navigate, Escape exits', async ({ browser }) => {
    const context = await browser.newContext();
    const page = await context.newPage();

    const email = `onboard-keys-${uniqueId()}@test.com`;
    await registerUser(page, email);

    await page.goto('/onboarding');
    await expect(page.getByText('Step 1 of 6', { exact: true })).toBeVisible({ timeout: 10000 });

    // ArrowRight → Step 2
    await page.keyboard.press('ArrowRight');
    await expect(page.getByText('Step 2 of 6', { exact: true })).toBeVisible({ timeout: 5000 });

    // ArrowLeft → Step 1
    await page.keyboard.press('ArrowLeft');
    await expect(page.getByText('Step 1 of 6', { exact: true })).toBeVisible({ timeout: 5000 });

    // Escape → /projects
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL('/projects', { timeout: 10000 });

    await page.close();
    await context.close();
  });
});
