import { test, expect } from '@playwright/test';
import {
  uniqueId,
  registerUser,
  createProjectAndNavigate,
  inviteExpert,
  openOwnerAndExpert,
  submitOpinion,
} from './helpers';

test.describe('Project Detail: Edge Cases', () => {
  test('empty project shows no results message', async ({ page }) => {
    const email = `detail-empty-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Empty', 'Project');

    const projectName = `Empty Project ${Date.now()}`;
    await createProjectAndNavigate(page, projectName);

    // No results message: "Results will appear once experts submit their opinions."
    await expect(page.getByText(/results will appear/i)).toBeVisible({ timeout: 10000 });
  });

  test('update existing opinion shows Update button and confirms', async ({ page }) => {
    const email = `detail-update-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Updater', 'Tester');

    const projectName = `Update Test ${Date.now()}`;
    await createProjectAndNavigate(page, projectName);

    // Submit initial opinion
    await submitOpinion(page, 'Tester', ['20', '40', '60']);
    await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible({ timeout: 5000 });

    // Wait for fetchData() to complete: button text changes to "Update Opinion"
    const updateBtn = page.getByRole('button', { name: 'Update Opinion' });
    await expect(updateBtn).toBeVisible({ timeout: 10000 });
    await expect(updateBtn).toBeDisabled();

    // Now change a value to enable the button (fetchData already done, won't overwrite)
    const peakField = page.getByRole('textbox', { name: 'Best guess' }).first();
    await peakField.fill('50');
    await peakField.blur();

    // Button should now be enabled
    await expect(updateBtn).toBeEnabled({ timeout: 5000 });
    await updateBtn.click();
    await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible({ timeout: 5000 });
  });

  test('switch Triangle and Centroid visualization tabs', async ({ page }) => {
    const email = `detail-viz-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Viz', 'Tester');

    const projectName = `Viz Tabs ${Date.now()}`;
    await createProjectAndNavigate(page, projectName);

    // Submit opinion so results appear
    await submitOpinion(page, 'Viz Expert', ['20', '40', '60']);
    await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible({ timeout: 5000 });

    // Results and visualization should be visible
    await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({
      timeout: 10000,
    });

    // Landscape is the default tab; Triangle and Centroid are also present.
    const triangleTab = page.getByRole('tab', { name: /triangle/i });
    const centroidTab = page.getByRole('tab', { name: /centroid/i });

    await expect(triangleTab).toBeVisible();
    await expect(centroidTab).toBeVisible();

    // Switch to Centroid tab
    await centroidTab.click();
    await expect(centroidTab).toHaveAttribute('aria-selected', 'true');
    await expect(triangleTab).toHaveAttribute('aria-selected', 'false');

    // Switch back to Triangle tab
    await triangleTab.click();
    await expect(triangleTab).toHaveAttribute('aria-selected', 'true');
    await expect(centroidTab).toHaveAttribute('aria-selected', 'false');
  });

  test('toggle Show Individual Opinions checkbox', async ({ page }) => {
    const email = `detail-indiv-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Indiv', 'Tester');

    const projectName = `Individual ${Date.now()}`;
    await createProjectAndNavigate(page, projectName);

    // Submit opinion
    await submitOpinion(page, 'Individual Expert', ['30', '50', '70']);
    await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible({ timeout: 5000 });

    // Wait for results
    await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({
      timeout: 10000,
    });

    // The "Show individual opinions" control lives in the Triangle tab, which is
    // no longer the default (Landscape is), so select it before touching the checkbox.
    await page.getByRole('tab', { name: /triangle/i }).click();

    // Find and toggle the checkbox
    const checkbox = page.getByLabel(/show individual/i);
    await expect(checkbox).toBeVisible();

    // Toggle on
    await checkbox.check();
    await expect(checkbox).toBeChecked();

    // Toggle off
    await checkbox.uncheck();
    await expect(checkbox).not.toBeChecked();
  });
});

// Tests requiring manual browser context management
test.describe('Project Detail: Multi-Context', () => {
  test('clicking team member opens profile dialog', async ({ browser }) => {
    const { ownerPage, expertPage, close } = await openOwnerAndExpert(browser);

    const ownerEmail = `detail-team-owner-${uniqueId()}@test.com`;
    const expertEmail = `detail-team-expert-${uniqueId()}@test.com`;

    await registerUser(ownerPage, ownerEmail, 'Team', 'Owner');
    await registerUser(expertPage, expertEmail, 'Team', 'Expert');

    const projectName = `Team Dialog ${Date.now()}`;
    await createProjectAndNavigate(ownerPage, projectName);

    await inviteExpert(ownerPage, expertEmail);

    // Expert accepts
    await expertPage.reload();
    await expertPage.getByRole('tab', { name: 'Invitations' }).click();
    await expect(expertPage.getByRole('heading', { name: projectName })).toBeVisible({ timeout: 10000 });
    await expertPage.getByRole('button', { name: 'Accept Invitation' }).click();

    // Wait for acceptance confirmation before owner reload
    await expect(expertPage.getByRole('button', { name: 'Accept Invitation' })).toBeHidden({
      timeout: 10000,
    });

    // Owner reloads to see team member
    await ownerPage.reload();

    // Click the team member's name button to open profile dialog
    const memberButton = ownerPage.getByRole('button', { name: 'Team Expert', exact: true });
    await expect(memberButton).toBeVisible({ timeout: 10000 });
    await memberButton.click();

    // Profile dialog should show member name
    const profileDialog = ownerPage.getByRole('dialog');
    await expect(profileDialog).toBeVisible({ timeout: 5000 });
    await expect(profileDialog.getByText('Team Expert')).toBeVisible();

    // Escape closes dialog
    await ownerPage.keyboard.press('Escape');
    await expect(profileDialog).toBeHidden({ timeout: 5000 });

    await close();
  });

  test('language switch to Czech persists across navigation', async ({ browser }) => {
    // The config's storage state has seeded English. An init script would write it again on every
    // navigation and undo the switch below.
    const context = await browser.newContext();
    const page = await context.newPage();

    await page.goto('/');
    await expect(page.getByText(/best compromise/i).first()).toBeVisible({ timeout: 10000 });

    // Switch to Czech (aria-label is "EN, switch to Czech")
    await page.getByRole('button', { name: /switch to Czech/i }).click();

    // Verify Czech text appears on landing page
    await expect(page.getByText(/Nejlepší kompromis/i).first()).toBeVisible({ timeout: 5000 });

    // Navigate to about page, where Czech should persist (no initScript overriding)
    await page.goto('/about');

    // "O metodě BeCoMe" is the Czech about page title
    await expect(page.getByText('O metodě BeCoMe')).toBeVisible({ timeout: 10000 });

    await page.close();
    await context.close();
  });
});
