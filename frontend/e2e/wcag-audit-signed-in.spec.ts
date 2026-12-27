import { test, expect, type Page } from '@playwright/test';

import { mockApp, USER } from './assistant-app';
import { headingOrderViolations, settle, violationsOf } from './axe';
import { openChart } from './chart-panel';
import { settled } from './contrast';
import { expectDialogOpened } from './helpers';
import { mockProject } from './project-app';

/**
 * The signed-in pages, what opens over them and the steps of the tour, in both themes and at the width of
 * a desktop and of a phone. Routes answer every request, so nothing needs the API. Each state shows that
 * it is there before axe looks. The level of each heading is checked too: `heading-order` compares a
 * heading with the one before it, so a third level that follows another part's second one passes it.
 */

const AT = '2026-01-01T00:00:00Z';

const LISTED = {
  id: 'p1', cursor: 'p1', name: 'Budget', description: 'What to spend on the levees', scale_min: 0, scale_max: 100,
  scale_unit: '%', admin_id: USER.id, created_at: AT, member_count: 3, is_example: false, role: 'admin',
};
const LONG_NAME = 'Protectionofthelowerriverbasinagainstfloodsofahundredyearsandmore';
const LISTED_LONG = { ...LISTED, id: 'p2', cursor: 'p2', name: LONG_NAME, admin_id: 'u2', role: 'expert' };

const INVITATION = {
  id: 'i1', project_id: 'p3', project_name: 'Flood prevention', project_description: 'Which dam to build',
  project_scale_min: 0, project_scale_max: 100, project_scale_unit: '%', inviter_email: 'grace@example.com',
  inviter_first_name: 'Grace', current_experts_count: 3, invited_at: AT,
};

const member = (id: string, firstName: string, lastName: string, role: string) => ({
  user_id: id, email: `${id}@example.com`, first_name: firstName, last_name: lastName, photo_url: null, role,
  joined_at: AT,
});

const opinion = (id: string, userId: string, firstName: string, lastName: string) => ({
  id, user_id: userId, user_email: null, user_first_name: firstName, user_last_name: lastName, position: 'Analyst',
  lower_bound: 40, peak: 45, upper_bound: 50, centroid: 45, created_at: AT, updated_at: AT,
});

const VALUE = { lower: 40, peak: 45, upper: 50, centroid: 45 };

/** `/projects/p1` with the opinion of the signed-in person, one of another and a verdict on the result. */
async function openProject(page: Page, changes: Record<string, unknown> = {}) {
  await mockProject(page, changes);
  const answers = {
    members: [member(USER.id, USER.first_name, USER.last_name, 'admin'), member('u2', 'Grace', 'Expert', 'expert')],
    opinions: [opinion('o1', USER.id, USER.first_name, USER.last_name), opinion('o2', 'u2', 'Grace', 'Expert')],
    result: {
      best_compromise: VALUE, arithmetic_mean: VALUE, median: VALUE, max_error: 0, num_experts: 2,
      agreement_level: 'high', likert_value: 50, likert_decision: 'Neutral', likert_recommendation: 'Neutral',
      calculated_at: AT,
    },
  };
  for (const [part, json] of Object.entries(answers)) {
    await page.route(`**/api/v1/projects/p1/${part}`, (route) => route.fulfill({ json }));
  }
  await page.goto('/projects/p1');
  await expect(page.getByRole('heading', { level: 1, name: 'Budget' })).toBeVisible();
}

async function expectHeadings(page: Page, level: number, names: ReadonlyArray<string | RegExp>) {
  for (const name of names) {
    await expect(page.getByRole('heading', { level, name })).toBeVisible();
  }
}

/** A page as it stands: the WCAG rules and the order of its headings. */
async function auditPage(page: Page, state: string) {
  await settle(page);
  expect.soft(await violationsOf(page), state).toEqual([]);
  expect.soft(await headingOrderViolations(page), `${state}, order of the headings`).toEqual([]);
}

/** A dialog or a question over a page: waits for it, audits it and closes it. */
async function auditDialog(page: Page, role: 'dialog' | 'alertdialog', name: string) {
  const dialog = page.getByRole(role, { name });
  await expectDialogOpened(dialog);
  expect.soft(await violationsOf(page, `[role="${role}"]`), name).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
}

for (const theme of ['light', 'dark'] as const) {
  for (const width of [1280, 390]) {
    test.describe(`WCAG Audit: signed in, ${theme} theme, ${width}px`, () => {
      // Below 1024 px the parts of a project are tabs.
      const narrow = width < 1024;
      test.use({ viewport: { width, height: 900 }, contextOptions: { reducedMotion: 'reduce' } });

      test.beforeEach(async ({ page }) => {
        await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
      });

      const openTab = async (page: Page, name: string) => {
        const tab = page.getByRole('tab', { name });
        await tab.click();
        await expect(tab).toHaveAttribute('aria-selected', 'true');
      };

      test('the projects page, its menu and dialogs, full and empty', async ({ page }) => {
        let empty = false;
        await mockApp(page, (route) => route.abort());
        await page.route('**/api/v1/projects?*', (route) => route.fulfill({ json: empty ? [] : [LISTED, LISTED_LONG] }));
        await page.route('**/api/v1/invitations', (route) => route.fulfill({ json: empty ? [] : [INVITATION] }));
        await page.goto('/projects');
        await expect(page.locator('html')).toHaveClass(theme);
        await expectHeadings(page, 2, ['Budget', LONG_NAME]);
        await auditPage(page, 'the list of projects');

        const options = page.getByRole('button', { name: 'Project options: Budget' });
        const menu = page.getByRole('menu');
        await options.click();
        await expect(menu.getByRole('menuitem', { name: 'Delete Project' })).toBeVisible();
        await settled(menu);
        // The menu is modal and hides the page behind it, so only the menu is audited.
        expect.soft(await violationsOf(page, '[role="menu"]'), 'the menu of a card').toEqual([]);
        await menu.getByRole('menuitem', { name: 'Delete Project' }).click();
        await auditDialog(page, 'alertdialog', 'Delete Project?');

        await page.getByRole('button', { name: 'New Project' }).click();
        await auditDialog(page, 'dialog', 'Create New Project');

        await openTab(page, 'Invitations');
        await expectHeadings(page, 2, ['Flood prevention']);
        await auditPage(page, 'an invitation');

        empty = true;
        await page.goto('/projects');
        await expectHeadings(page, 2, ['No projects yet']);
        await auditPage(page, 'no projects');
        await openTab(page, 'Invitations');
        await expectHeadings(page, 2, ['No pending invitations']);
        await auditPage(page, 'no invitations');
      });

      test('an example project: its parts and its charts', async ({ page }) => {
        await openProject(page, { is_example: true });
        await expect(page.locator('html')).toHaveClass(theme);
        await expectHeadings(page, 2, ['This is an example project', 'Your Opinion', 'Other Opinions']);
        await expect(page.getByRole('rowheader', { name: /Grace Expert/ }).first()).toBeVisible();
        if (narrow) {
          await auditPage(page, 'the opinions');
          await openTab(page, 'Results');
        }
        await page.getByRole('button', { name: 'Supporting calculations' }).click();
        await expectHeadings(page, 2, [/Best Compromise/, 'Visualization']);
        await expectHeadings(page, 3, ['Agreement verdict', /Arithmetic Mean/, /Median/]);

        for (const chart of ['Landscape', 'Triangle', 'Centroid'] as const) {
          const panel = await openChart(page, chart);
          await expect(panel.locator('svg').first()).toBeVisible();
          if (chart === 'Triangle') await page.getByRole('checkbox', { name: 'Show individual opinions' }).click();
          await auditPage(page, `the ${chart} chart`);
        }

        if (narrow) await openTab(page, 'Team');
        await expect(page.getByRole('table', { name: 'Team members table' })).toBeVisible();
        if (narrow) await auditPage(page, 'the team');
      });

      test('the dialogs of a project', async ({ page }) => {
        await openProject(page);
        await expect(page.locator('html')).toHaveClass(theme);
        await page.getByRole('button', { name: 'Invite Experts' }).click();
        await auditDialog(page, 'dialog', 'Invite Expert');

        await page.getByRole('button', { name: 'Delete', exact: true }).click();
        await auditDialog(page, 'alertdialog', 'Delete Project?');

        await page.getByRole('button', { name: 'Delete my opinion' }).click();
        await auditDialog(page, 'alertdialog', 'Delete your opinion?');

        if (narrow) await openTab(page, 'Team');
        await page.getByRole('button', { name: 'Grace Expert', exact: true }).click();
        await auditDialog(page, 'dialog', 'Grace Expert');
        await page.getByRole('button', { name: 'Remove Grace Expert from team' }).click();
        await auditDialog(page, 'alertdialog', 'Remove from the project?');

        await openProject(page, { role: 'expert', admin_id: 'u2' });
        await page.getByRole('button', { name: 'Leave project' }).click();
        await auditDialog(page, 'alertdialog', 'Leave this project?');
      });

      test('the profile and its questions', async ({ page }) => {
        await mockProject(page);
        await page.route('**/api/v1/auth/me', (route) =>
          route.fulfill({ json: { ...USER, photo_url: '/favicon.svg' } }),
        );
        await page.goto('/profile');
        await expect(page.locator('html')).toHaveClass(theme);
        await expectHeadings(page, 1, [`${USER.first_name} ${USER.last_name}`]);
        await expectHeadings(page, 2, ['Edit Profile', 'Change Password', 'Download Your Data', 'Danger Zone']);
        await auditPage(page, 'the profile');

        await page.getByRole('button', { name: 'Delete photo' }).click();
        await auditDialog(page, 'alertdialog', 'Delete your photo?');

        await page.getByRole('button', { name: 'Delete Account' }).click();
        // The projects the person owns come into the dialog after it has opened.
        await expect(page.getByRole('combobox', { name: 'Budget' })).toBeVisible();
        await auditDialog(page, 'alertdialog', 'Delete Account?');
      });

      test('every step of the tour', async ({ page }) => {
        const steps = [
          'Welcome to BeCoMe', 'Create a Project', 'Invite Experts', 'Enter Your Opinion', 'View Results',
          // Only a build with the flag has this step.
          ...(process.env.VITE_ASSISTANT_ENABLED === 'true' ? ['Ask the assistant'] : []),
          "You're Ready!",
        ];
        await mockApp(page, (route) => route.abort());
        await page.goto('/onboarding');
        await expect(page.locator('html')).toHaveClass(theme);

        for (const [index, title] of steps.entries()) {
          if (index > 0) {
            await page.getByRole('button', { name: index === 1 ? 'Get Started' : 'Next' }).click();
          }
          // The first and the last step head the page themselves.
          await expectHeadings(page, index === 0 || index === steps.length - 1 ? 1 : 2, [title]);
          await expect(page.getByText(`Step ${index + 1} of ${steps.length}`, { exact: true })).toBeVisible();
          await auditPage(page, `the step "${title}"`);
        }
      });
    });
  }
}
