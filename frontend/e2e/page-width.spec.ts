import { test, expect, type Locator, type Page } from '@playwright/test';
import { mockApp, USER } from './assistant-app';
import { mockProject } from './project-app';

/** No page is wider than the screen it is shown on, down to 320 px. */

const WINDOWS = [
  { width: 320, height: 256 },
  { width: 390, height: 844 },
];

const LANGUAGES = [
  {
    language: 'en', results: 'Results', team: 'Team',
    bounds: ['Lower (pessimistic)', 'Peak (most preferred)', 'Upper (optimistic)'],
  },
  {
    language: 'cs', results: 'Výsledky', team: 'Tým',
    bounds: ['Dolní (pesimistický)', 'Vrchol (nejvhodnější)', 'Horní (optimistický)'],
  },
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

/** The text spacing a reader may set, WCAG 1.4.12. Without transitions it holds before the first measure. */
const TEXT_SPACING = `
  * { transition: none !important; }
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

/** Where the letters stand, which can be wider than the element that holds them. */
const textBox = (text: Locator) =>
  text.evaluate((element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    const { left, right, top, bottom } = range.getBoundingClientRect();
    return { left, right, top, bottom };
  });

const NAME = 'Protipovodňová'.padEnd(60, 'ochrana');
const DESCRIPTION = 'https://example.org/'.padEnd(90, 'report');
const LONG_USER = {
  ...USER,
  first_name: 'M'.repeat(100),
  last_name: 'M'.repeat(100),
  email: `${'a'.repeat(64)}@${'b'.repeat(60)}.com`,
};

for (const viewport of WINDOWS) {
  for (const { language, results, team, bounds } of LANGUAGES) {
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
        await mockProject(page, { name: NAME, description: DESCRIPTION });
        await page.goto('/projects/p1');
        await expect(page.getByRole('heading', { level: 1, name: NAME })).toBeVisible();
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
        // The longest unit a project takes, in one word, and no other long text beside it.
        await mockProject(page, { name: 'Dam', scale_unit: 'm'.repeat(50) });
        await page.goto('/projects/p1');
        await expect(page.getByRole('heading', { level: 1, name: 'Dam' })).toBeVisible();
        await expectNoSideScroll(page, 'opinions');

        await page.getByRole('tab', { name: results, exact: true }).click();
        await expect(page.getByText('(ΓΩMean)')).toBeVisible();
        await expectNoSideScroll(page, 'results');
      });

      test('the captions of the result stand clear of each other, and its tabs in their strip', async ({ page }) => {
        await mockProject(page);
        await page.goto('/projects/p1');
        await page.getByRole('tab', { name: results, exact: true }).click();
        await expect(page.getByText('(ΓΩMean)')).toBeVisible();
        await page.evaluate(() => document.fonts.ready);

        for (const spacing of ['', TEXT_SPACING]) {
          if (spacing) await page.addStyleTag({ content: spacing });
          const captions = await Promise.all(bounds.map((name) => textBox(page.getByText(name, { exact: true }))));
          for (const [index, box] of captions.entries()) {
            for (const other of captions.slice(index + 1)) {
              const apart = other.left - box.right >= 4 || other.top >= box.bottom;
              expect.soft(apart, `${JSON.stringify(box)} and ${JSON.stringify(other)}`).toBe(true);
            }
          }
          const strip = page.getByRole('tablist').last();
          expect.soft(await strip.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
          await expectNoSideScroll(page, `results${spacing && ' with text spacing'}`);
        }
      });

      test('a profile with a name and an address of one long word is not wider than the screen', async ({ page }) => {
        await mockApp(page, (route) => route.abort());
        await page.route('**/api/v1/auth/me', (route) => route.fulfill({ json: LONG_USER }));
        await page.goto('/profile');
        await expect(page.getByText(LONG_USER.email)).toBeVisible();
        await expectNoSideScroll(page, 'profile');
      });
    });
  }
}
