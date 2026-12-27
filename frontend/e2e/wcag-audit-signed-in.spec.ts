import { test, expect, type Page } from '@playwright/test';

import { mockApp, USER } from './assistant-app';
import { headingOrderViolations, settle, violationsOf } from './axe';
import { openChart } from './chart-panel';
import { settled } from './contrast';
import { expectDialogOpened } from './helpers';
import { member, mockProject, opinion, SENT_INVITATION } from './project-app';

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

const VALUE = { lower: 40, peak: 45, upper: 50, centroid: 45 };

const me = (role: string) => member(USER.id, USER.first_name, USER.last_name, role);

/**
 * `/projects/p1` with the opinion of the signed-in person, one of another, a third person who has not answered, an
 * invitation and a verdict on the result. `answers` takes the place of any of those.
 */
async function openProject(page: Page, changes: Record<string, unknown> = {}, answers: Record<string, unknown> = {}) {
  await mockProject(page, changes);
  const asExpert = changes.role === 'expert';
  const own = me(asExpert ? 'expert' : 'admin');
  const other = member('u2', 'Grace', 'Expert', asExpert ? 'admin' : 'expert');
  const all = {
    members: [own, other, member('u3', 'Petr', 'Novak', 'expert')],
    invitations: [SENT_INVITATION],
    opinions: [opinion('o1', own), opinion('o2', other)],
    result: {
      best_compromise: VALUE, arithmetic_mean: VALUE, median: VALUE, max_error: 0, num_experts: 2,
      agreement_level: 'high', likert_value: 50, likert_decision: 'Neutral', likert_recommendation: 'Neutral',
      calculated_at: AT,
    },
    ...answers,
  };
  for (const [part, json] of Object.entries(all)) {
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

/**
 * An open menu. It keeps the focus, so nothing behind it can be reached, and axe would report the hidden page
 * (`aria-hidden-focus`): only the menu is audited.
 */
async function auditMenu(page: Page, item: string, state: string) {
  const menu = page.getByRole('menu');
  await expect(menu.getByRole('menuitem', { name: item })).toBeVisible();
  await settled(menu);
  expect.soft(await violationsOf(page, '[role="menu"]'), state).toEqual([]);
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

        if (narrow) {
          await page.getByRole('button', { name: 'Open menu' }).click();
          const navigation = page.getByRole('region', { name: 'Mobile navigation' });
          await expect(navigation.getByRole('button', { name: 'Sign Out' })).toBeInViewport({ ratio: 1 });
          // It fades in outside `main`, where `settle` does not look.
          await expect(navigation).toHaveCSS('opacity', '1');
          await settled(navigation);
          expect.soft(await violationsOf(page, '#mobile-menu'), 'the navigation of a phone').toEqual([]);
          await page.keyboard.press('Escape');
          await expect(navigation).toHaveCount(0);
        } else {
          await page.getByRole('button', { name: `${USER.first_name} ${USER.last_name}` }).click();
          await auditMenu(page, 'Sign Out', 'the menu of the header');
          await page.keyboard.press('Escape');
          await expect(page.getByRole('menu')).toBeHidden();
        }

        await page.getByRole('button', { name: 'Project options: Budget' }).click();
        await auditMenu(page, 'Delete Project', 'the menu of a card');
        await page.getByRole('menuitem', { name: 'Delete Project' }).click();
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
        await openProject(page, { is_example: true }, { invitations: [] });
        await expect(page.locator('html')).toHaveClass(theme);
        await expectHeadings(page, 2, ['This is an example project', 'Your Opinion', 'Other Opinions']);
        await expect(page.getByRole('rowheader', { name: /Grace Expert/ }).first()).toBeVisible();
        await expect(page.getByRole('rowheader', { name: 'Petr Novak Awaiting response' })).toBeVisible();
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
        const team = page.getByRole('table', { name: 'Team members table' });
        await expect(team.getByRole('rowheader', { name: 'Petr Novak' })).toBeVisible();
        if (narrow) await auditPage(page, 'the team');
      });

      test('a project of its admin, and its dialogs', async ({ page }) => {
        await openProject(page);
        await expect(page.locator('html')).toHaveClass(theme);
        if (narrow) await openTab(page, 'Team');
        await expect(page.getByRole('table', { name: 'Team members table' }).getByRole('rowheader', { name: 'Lucie Vesela' })).toBeVisible();
        await auditPage(page, 'the team with an invitation');
        if (narrow) await openTab(page, 'Opinions');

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
        await page.getByRole('button', { name: 'Make Grace Expert the organizer' }).click();
        await auditDialog(page, 'alertdialog', 'Change the organizer?');
        await page.getByRole('button', { name: 'Revoke the invitation for Lucie Vesela' }).click();
        await auditDialog(page, 'alertdialog', 'Revoke the invitation?');

        await page.getByRole('button', { name: 'Export' }).click();
        await auditMenu(page, 'PDF report', 'the menu of the export');
      });

      test('a project as its expert sees it, and the question before leaving', async ({ page }) => {
        await openProject(page, { role: 'expert', admin_id: 'u2' });
        await expect(page.locator('html')).toHaveClass(theme);
        await expect(page.getByRole('button', { name: 'Leave project' })).toBeVisible();
        await expectHeadings(page, 2, ['Your Opinion', 'Other Opinions']);
        await auditPage(page, 'the project of an expert');
        if (narrow) {
          await openTab(page, 'Team');
          await expect(page.getByRole('table', { name: 'Team members table' })).toBeVisible();
          await auditPage(page, 'the team an expert sees');
        }

        await page.getByRole('button', { name: 'Leave project' }).click();
        await auditDialog(page, 'alertdialog', 'Leave this project?');
      });

      test('a project without an opinion', async ({ page }) => {
        await openProject(page, {}, { members: [me('admin')], invitations: [], opinions: [], result: null });
        await expect(page.locator('html')).toHaveClass(theme);
        await expect(page.getByText('No other opinions yet')).toBeVisible();
        if (narrow) {
          await auditPage(page, 'no opinions');
          await openTab(page, 'Results');
        }
        await expect(page.getByText('Results will appear once experts submit their opinions.')).toBeVisible();
        await auditPage(page, 'no result');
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
        await expect(page.getByRole('main').getByRole('img', { name: USER.first_name })).toBeVisible();
        await auditPage(page, 'the profile');

        await page.getByRole('button', { name: 'Delete photo' }).click();
        await auditDialog(page, 'alertdialog', 'Delete your photo?');

        await page.getByRole('button', { name: 'Delete Account' }).click();
        // The projects the person owns come into the dialog after it has opened.
        await expect(page.getByRole('combobox', { name: 'Budget' })).toBeVisible();
        await auditDialog(page, 'alertdialog', 'Delete Account?');

        await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: USER }));
        await page.goto('/profile');
        await expect(page.getByRole('button', { name: 'Upload photo' })).toBeVisible();
        await expect(page.getByRole('button', { name: 'Delete photo' })).toHaveCount(0);
        await expect(page.getByRole('main').getByText('AT', { exact: true })).toBeVisible();
        await auditPage(page, 'the profile without a photo');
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
