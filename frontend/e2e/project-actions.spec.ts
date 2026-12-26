import { test, expect, Page } from '@playwright/test';
import {
  uniqueId,
  registerUser,
  createProjectAndNavigate,
  inviteExpert,
  openOwnerAndExpert,
  submitOpinion,
} from './helpers';

test.describe.serial('Project Actions Flow', () => {
  let ownerPage: Page;
  let expertPage: Page;
  let closeBoth: () => Promise<void>;
  let projectName: string;
  const ownerEmail = `actions-owner-${uniqueId()}@test.com`;
  const expertEmail = `actions-expert-${uniqueId()}@test.com`;

  test.beforeAll(async ({ browser }) => {
    ({ ownerPage, expertPage, close: closeBoth } = await openOwnerAndExpert(browser));
  });

  test.afterAll(async () => {
    await closeBoth();
  });

  test('owner and expert register', async () => {
    await registerUser(ownerPage, ownerEmail, 'Action', 'Owner');
    await registerUser(expertPage, expertEmail, 'Action', 'Expert');
  });

  test('owner creates project and invites expert', async () => {
    projectName = `Actions Flow ${Date.now()}`;
    await createProjectAndNavigate(ownerPage, projectName);
    await inviteExpert(ownerPage, expertEmail);
  });

  test('expert accepts invitation and submits opinion', async () => {
    await expertPage.reload();
    await expertPage.waitForLoadState('networkidle');

    // Accept invitation
    await expertPage.getByRole('tab', { name: 'Invitations' }).click();
    await expect(expertPage.getByRole('heading', { name: projectName })).toBeVisible({ timeout: 10000 });
    await expertPage.getByRole('button', { name: 'Accept Invitation' }).click();

    // Navigate to project
    await expertPage.getByRole('tab', { name: /Projects/i }).click();
    await expertPage.getByRole('link', { name: projectName }).click();
    await expect(expertPage).toHaveURL(/\/projects\//, { timeout: 10000 });

    await submitOpinion(expertPage, 'Expert Tester', ['30', '50', '70']);
    await expect(expertPage.getByText('Opinion saved', { exact: true })).toBeVisible({
      timeout: 5000,
    });
  });

  test('expert deletes own opinion', async () => {
    // Reload to ensure fetchData() from previous save has completed
    await expertPage.reload();
    await expertPage.waitForLoadState('networkidle');

    // Delete opinion button should be visible after saving
    const deleteBtn = expertPage.getByRole('button', { name: /delete my opinion/i }).first();
    await expect(deleteBtn).toBeVisible({ timeout: 10000 });
    await deleteBtn.click();
    await expertPage
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Delete opinion' })
      .click();

    // Toast confirms deletion
    await expect(expertPage.getByText('Opinion deleted', { exact: true }).first()).toBeVisible({ timeout: 5000 });

    // Form should be empty (Save Opinion button instead of Update)
    await expect(expertPage.getByRole('button', { name: 'Save Opinion' })).toBeVisible({ timeout: 5000 });
  });

  test('expert re-submits opinion for next test', async () => {
    await submitOpinion(expertPage, 'Re-Expert', ['25', '45', '65']);
    await expect(expertPage.getByText('Opinion saved', { exact: true })).toBeVisible({
      timeout: 5000,
    });
  });

  test('owner removes team member', async () => {
    // Reload to see updated team
    await ownerPage.reload();
    await expect(ownerPage).toHaveURL(/\/projects\//, { timeout: 10000 });

    // Find the remove button for the expert (the X button in team table)
    const removeButton = ownerPage.getByRole('button', { name: /remove.*action expert/i });
    await expect(removeButton).toBeVisible({ timeout: 10000 });
    await removeButton.click();
    await ownerPage
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Remove member' })
      .click();

    // Toast confirms removal
    await expect(ownerPage.getByText('Member removed', { exact: true }).first()).toBeVisible({ timeout: 5000 });
  });
});

test.describe.serial('Decline Invitation Flow', () => {
  let ownerPage: Page;
  let expertPage: Page;
  let closeBoth: () => Promise<void>;
  let projectName: string;
  const ownerEmail = `decline-owner-${uniqueId()}@test.com`;
  const expertEmail = `decline-expert-${uniqueId()}@test.com`;

  test.beforeAll(async ({ browser }) => {
    ({ ownerPage, expertPage, close: closeBoth } = await openOwnerAndExpert(browser));
  });

  test.afterAll(async () => {
    await closeBoth();
  });

  test('setup: register users and create project', async () => {
    await registerUser(ownerPage, ownerEmail, 'Decline', 'Owner');
    await registerUser(expertPage, expertEmail, 'Decline', 'Expert');

    projectName = `Decline Flow ${Date.now()}`;
    await createProjectAndNavigate(ownerPage, projectName);
    await inviteExpert(ownerPage, expertEmail);
  });

  test('expert declines invitation', async () => {
    // Navigate to projects page explicitly
    await expertPage.goto('/projects');
    await expertPage.waitForLoadState('networkidle');

    // Switch to Invitations tab
    await expertPage.getByRole('tab', { name: 'Invitations' }).click();
    await expect(expertPage.getByRole('heading', { name: projectName })).toBeVisible({ timeout: 10000 });

    // Decline the invitation
    await expertPage.getByRole('button', { name: 'Decline' }).first().click();

    // After decline + fetchData(), the Decline button should be gone (no more invitations)
    await expect(expertPage.getByRole('button', { name: /^Decline:/ })).toBeHidden({ timeout: 10000 });
  });
});
