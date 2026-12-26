import AxeBuilder from '@axe-core/playwright';
import { test, expect, type Page } from '@playwright/test';

import { mockApp, USER } from './assistant-app';
import { mockProject } from './project-app';

// `heading-order` is a best-practice rule of axe, so the WCAG tags of the other audits leave it out.
// Each test looks for the headings of its state first, so that an empty or a failed page cannot pass.
// The level of each is checked too: axe compares a heading with the one before it, so a third level that
// follows another part's second one passes.
async function expectHeadingsInOrder(page: Page, level: number, shown: ReadonlyArray<string | RegExp>) {
  for (const name of shown) {
    await expect(page.getByRole('heading', { level, name })).toBeVisible();
  }
  const { violations } = await new AxeBuilder({ page }).withRules(['heading-order']).analyze();
  expect(violations).toEqual([]);
}

test.describe('Heading order: public pages', () => {
  test.beforeEach(async ({ page }) => {
    await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  });

  for (const { path, title } of [
    { path: '/', title: /Many expert opinions/ },
    { path: '/about', title: 'About BeCoMe' },
    { path: '/docs', title: 'Documentation' },
    { path: '/faq', title: 'Frequently Asked Questions' },
    { path: '/privacy', title: 'Privacy' },
    { path: '/terms', title: 'Terms of use' },
    { path: '/case-studies', title: 'Case Studies' },
    { path: '/case-study/budget', title: 'COVID-19 Budget Support' },
    { path: '/login', title: 'Welcome Back' },
    { path: '/register', title: 'Create Account' },
    { path: '/forgot-password', title: 'Reset your password' },
    { path: '/reset-password', title: 'Choose a new password' },
    { path: '/verify-email', title: 'Confirm your email' },
    { path: '/nonexistent-route', title: '404' },
  ]) {
    test(path, async ({ page }) => {
      await page.goto(path);
      await page.waitForLoadState('networkidle');

      await expectHeadingsInOrder(page, 1, [title]);
    });
  }
});

test.describe('Heading order: signed-in pages', () => {
  test('an example project with a result', async ({ page }) => {
    const value = { lower: 40, peak: 45, upper: 50, centroid: 45 };
    const at = '2026-01-01T00:00:00Z';
    const opinion = (id: string, userId: string, firstName: string) => ({
      id, user_id: userId, user_email: null, user_first_name: firstName, user_last_name: 'Expert', position: 'Analyst',
      lower_bound: 40, peak: 45, upper_bound: 50, centroid: 45, created_at: at, updated_at: at,
    });
    await mockProject(page, { is_example: true });
    await page.route('**/api/v1/projects/p1/opinions', (route) =>
      route.fulfill({ json: [opinion('o1', USER.id, USER.first_name), opinion('o2', 'u2', 'Grace')] }),
    );
    await page.route('**/api/v1/projects/p1/result', (route) =>
      route.fulfill({
        json: {
          best_compromise: value, arithmetic_mean: value, median: value, max_error: 0, num_experts: 2,
          agreement_level: 'high', likert_value: 50, likert_decision: 'Neutral', likert_recommendation: 'Neutral',
          calculated_at: at,
        },
      }),
    );

    await page.goto('/projects/p1');
    await page.getByRole('button', { name: 'Supporting calculations' }).click();
    await expect(page.getByRole('rowheader', { name: /Grace Expert/ })).toBeVisible();
    for (const name of ['Agreement verdict', /Arithmetic Mean/, /Median/]) {
      await expect(page.getByRole('heading', { level: 3, name })).toBeVisible();
    }

    await expectHeadingsInOrder(page, 2, [
      'This is an example project', 'Your Opinion', 'Other Opinions', /Best Compromise/, 'Visualization',
    ]);
  });

  for (const { tab, title } of [
    { tab: 'My Projects', title: 'No projects yet' },
    { tab: 'Invitations', title: 'No pending invitations' },
  ]) {
    test(`the empty tab ${tab} of the projects page`, async ({ page }) => {
      await mockApp(page, (route) => route.abort());
      await page.route('**/api/v1/projects?*', (route) => route.fulfill({ json: [] }));
      await page.route('**/api/v1/invitations', (route) => route.fulfill({ json: [] }));

      await page.goto('/projects');
      await page.getByRole('tab', { name: tab }).click();

      await expectHeadingsInOrder(page, 2, [title]);
    });
  }

  test('the profile page', async ({ page }) => {
    await mockApp(page, (route) => route.abort());

    await page.goto('/profile');

    await expectHeadingsInOrder(page, 2, [
      'Edit Profile', 'Change Password', 'Download Your Data', 'Danger Zone',
    ]);
  });
});
