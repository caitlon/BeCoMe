import { test, expect, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';

/** No page is wider than the screen it is shown on, down to 320 px. */

const WINDOWS = [
  { width: 320, height: 256 },
  { width: 390, height: 844 },
];

const LANGUAGES = [
  { language: 'en', results: 'Results', team: 'Team' },
  { language: 'cs', results: 'Výsledky', team: 'Tým' },
];

const PUBLIC_PAGES = [
  '/',
  '/about',
  '/docs',
  '/faq',
  '/case-studies',
  '/case-study/budget',
  '/privacy',
  '/terms',
  '/login',
  '/register',
  '/forgot-password',
];

/** The text spacing a reader may set, WCAG 1.4.12. */
const TEXT_SPACING = `
  * { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; }
  p { margin-bottom: 2em !important; }
`;

/** Retried, because an entrance animation can widen a page for a moment. */
async function expectNoSideScroll(page: Page, what: string) {
  await expect
    .configure({ soft: true })
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), {
      message: `${what}: px wider than the screen`,
    })
    .toBe(0);
}

/** The last button of the terms: on the screen, and grown with a text of two lines. */
async function expectTermsButtonWhole(page: Page) {
  const button = page.getByRole('main').locator('a[href="/privacy"]');
  const { x, width, height } = (await button.boundingBox())!;
  const text = await button.evaluate((element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    return range.getBoundingClientRect().height;
  });
  expect.soft(height - text).toBeGreaterThanOrEqual(12);
  expect.soft(x).toBeGreaterThanOrEqual(0);
  expect.soft(x + width).toBeLessThanOrEqual(page.viewportSize()!.width);
}

const AT = '2026-12-26T10:00:00Z';
const NUMBER = { lower: 40, peak: 45, upper: 50, centroid: 45 };
const PROJECT = {
  id: 'project',
  name: 'Protipovodňová'.padEnd(60, 'ochrana'),
  description: 'https://example.org/'.padEnd(90, 'report'),
  scale_min: 0,
  scale_max: 100,
  scale_unit: '%',
  admin_id: 'e2e-user',
  created_at: AT,
  member_count: 1,
  is_example: false,
  role: 'admin',
};
const MEMBER = { user_id: 'e2e-user', email: 'ada@example.com', first_name: 'Ada', last_name: 'Tester', photo_url: null };
const PROJECT_ANSWERS = {
  '': PROJECT,
  '/members': [{ ...MEMBER, role: 'admin', joined_at: AT }],
  '/invitations': [],
  '/opinions': [{ ...MEMBER, ...NUMBER, id: 'opinion', user_first_name: 'Ada', user_last_name: 'Tester', position: 'Analyst', lower_bound: 40, upper_bound: 50, created_at: AT, updated_at: AT }],
  '/result': {
    best_compromise: NUMBER, arithmetic_mean: NUMBER, median: NUMBER, max_error: 0, num_experts: 1,
    agreement_level: 'high', likert_value: null, likert_decision: null, likert_recommendation: null, calculated_at: AT,
  },
};

for (const viewport of WINDOWS) {
  for (const { language, results, team } of LANGUAGES) {
    test.describe(`${viewport.width} px, ${language}`, () => {
      test.use({ viewport });

      test.beforeEach(async ({ page }) => {
        await page.emulateMedia({ reducedMotion: 'reduce' });
        await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
      });

      test('no public page is wider than the screen', async ({ page }) => {
        test.setTimeout(120_000);
        await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'signed out' } }));

        for (const path of PUBLIC_PAGES) {
          await page.goto(path);
          await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
          await expect(page.locator('html')).toHaveAttribute('lang', language);
          await page.evaluate(() => document.fonts.ready);
          await expectNoSideScroll(page, path);
          if (viewport.width > 320) continue;
          await page.addStyleTag({ content: TEXT_SPACING });
          await expectNoSideScroll(page, `${path} with text spacing`);
          if (path === '/terms') await expectTermsButtonWhole(page);
        }
      });

      test('a project with long words is not wider than the screen', async ({ page }) => {
        await mockApp(page, (route) => route.abort());
        for (const [path, json] of Object.entries(PROJECT_ANSWERS)) {
          await page.route(`**/api/v1/projects/project${path}`, (route) => route.fulfill({ json }));
        }
        await page.goto('/projects/project');
        await expect(page.getByRole('heading', { level: 1, name: PROJECT.name })).toBeVisible();
        await expectNoSideScroll(page, 'opinions');

        await page.getByRole('tab', { name: team, exact: true }).click();
        await expectNoSideScroll(page, 'team');

        await page.getByRole('tab', { name: results, exact: true }).click();
        const label = page.getByText('(ΓΩMean)');
        await expect(label).toBeVisible();
        await expectNoSideScroll(page, 'results');

        const inside = (await label.boundingBox())!;
        const card = (await page.locator('.border-primary').filter({ has: label }).boundingBox())!;
        expect(inside.x).toBeGreaterThanOrEqual(card.x);
        expect(inside.x + inside.width).toBeLessThanOrEqual(card.x + card.width);
      });

      test('a project with a long unit is not wider than the screen', async ({ page }) => {
        await mockApp(page, (route) => route.abort());
        // The longest unit a project takes, in one word, and no other long text beside it.
        const project = { ...PROJECT, name: 'Dam', description: null, scale_unit: 'm'.repeat(50) };
        for (const [path, json] of Object.entries({ ...PROJECT_ANSWERS, '': project })) {
          await page.route(`**/api/v1/projects/project${path}`, (route) => route.fulfill({ json }));
        }
        await page.goto('/projects/project');
        await expect(page.getByRole('heading', { level: 1, name: project.name })).toBeVisible();
        await expectNoSideScroll(page, 'opinions');

        await page.getByRole('tab', { name: results, exact: true }).click();
        await expect(page.getByText('(ΓΩMean)')).toBeVisible();
        await expectNoSideScroll(page, 'results');
      });
    });
  }
}
