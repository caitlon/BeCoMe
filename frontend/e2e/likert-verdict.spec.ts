import { test, expect } from '@playwright/test';

import { registerUser, uniqueId, createProjectAndNavigate, submitOpinion } from './helpers';

/**
 * A project on the 0-100 scale with no unit is a Likert agreement project: its result
 * names the closest step of the scale under the number. The path crosses three layers
 * that each broke on their own once: the form refused an empty unit, the API dropped
 * the reading, and no component rendered it.
 */
const CLOSEST = /^On the agreement scale the result is closest to/;

test.describe('Closest step of the agreement scale', () => {
  test('a project with the unit left empty names the step under its result', async ({ page }) => {
    await registerUser(page, `likert-${uniqueId()}@test.com`, 'Alex', 'Novak');

    const projectName = `Likert ${uniqueId()}`;
    await page.getByRole('button', { name: /new project/i }).first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await dialog.getByPlaceholder('Enter project name').fill(projectName);
    // The dialog opens on 0 to 100. The unit stays empty, and that is the whole point.
    await expect(dialog.getByPlaceholder('Min')).toHaveValue('0');
    await expect(dialog.getByPlaceholder('Max')).toHaveValue('100');
    await expect(dialog.getByLabel('Unit')).toHaveValue('');
    await dialog.getByRole('button', { name: 'Create Project' }).click();
    await expect(dialog).toBeHidden({ timeout: 10000 });

    await page.getByRole('link', { name: projectName }).click();
    await expect(page).toHaveURL(/\/projects\//, { timeout: 10000 });

    // One expert at (60, 75, 90): every aggregate equals the input, so the compromise
    // centroid is exactly 75, the "Rather agree" position.
    await page.getByLabel('Position').first().fill('Head of Department');
    await page.getByRole('textbox', { name: 'Lowest' }).first().fill('60');
    await page.getByRole('textbox', { name: 'Best guess' }).first().fill('75');
    await page.getByRole('textbox', { name: 'Highest' }).first().fill('90');
    await page.getByRole('button', { name: 'Save Opinion' }).click();

    await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({
      timeout: 15000,
    });
    await expect(page.getByText(CLOSEST)).toHaveText(
      'On the agreement scale the result is closest to "Rather agree" (75).',
    );
    await expect(page.getByText(/^This does not say whether the experts agree/)).toBeVisible();
  });

  test('a project with a unit names no step', async ({ page }) => {
    await registerUser(page, `likert-unit-${uniqueId()}@test.com`, 'Alex', 'Novak');

    await createProjectAndNavigate(page, `Unit ${uniqueId()}`);

    await submitOpinion(page, 'Head of Department', ['60', '75', '90']);

    await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({
      timeout: 15000,
    });
    await expect(page.getByText(CLOSEST)).toHaveCount(0);
  });
});
