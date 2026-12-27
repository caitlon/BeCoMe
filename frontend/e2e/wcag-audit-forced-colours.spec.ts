import { test, expect, type Locator, type Page } from '@playwright/test';

import { openChart, openChartProject, PANELS } from './chart-panel';
import { bestPaintedContrast, boxOf, paintedContrast, settled } from './contrast';
import { registerUser, uniqueId } from './helpers';

/**
 * Windows high contrast, as Chromium emulates it: the focus, what is selected and what speaks by its fill are
 * read from the pixels, at 3:1. The palette of the system follows the colour scheme and not the theme of the site,
 * so the light site is met on a dark system too.
 */

const MARK = 3;

async function expectPainted(page: Page, mark: { x: number; y: number }, beside: { x: number; y: number }, what: string) {
  expect(await paintedContrast(page, mark, beside), what).toBeGreaterThanOrEqual(MARK);
}

/** A line one pixel wide. Its box can start on half a pixel, so the line is looked for in the two pixels there. */
async function expectThinLine(page: Page, at: [{ x: number; y: number }, { x: number; y: number }], beside: { x: number; y: number }, what: string) {
  const ratios = [await paintedContrast(page, at[0], beside), await paintedContrast(page, at[1], beside)];
  expect(Math.max(...ratios), what).toBeGreaterThanOrEqual(MARK);
}

/** The outline of the focused control, two pixels away from it. */
async function expectFocusOutline(page: Page, control: Locator, what: string) {
  await control.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(control).toBeFocused();
  await settled(control);
  const { left, midY } = await boxOf(control);
  await expectPainted(page, { x: left - 3, y: midY }, { x: left - 7, y: midY }, what);
}

for (const system of ['light', 'dark'] as const) {
  test.describe(`Forced colours: ${system} system`, () => {
    test.beforeEach(async ({ page }) => {
      await page.emulateMedia({ forcedColors: 'active', colorScheme: system, reducedMotion: 'reduce' });
      await page.addInitScript(() => localStorage.setItem('become-theme', 'light'));
    });

    test('the focus of a field and a button', async ({ page }) => {
      await page.goto('/login');
      await expect(page.locator('body')).toHaveCSS('background-color', system === 'light' ? 'rgb(255, 255, 255)' : 'rgb(0, 0, 0)');
      await expectFocusOutline(page, page.getByPlaceholder('you@example.com'), 'field');
      await expectFocusOutline(page, page.getByRole('button', { name: /switch to/ }), 'button');
    });

    test('the filled button, the selected tab and the row of a menu', async ({ page }) => {
      await registerUser(page, `forced-${system}-${uniqueId()}@test.com`, 'Mark', 'Reader');
      const create = page.getByRole('button', { name: 'New Project' });
      await settled(create);
      const edge = await boxOf(create);
      const at = (x: number) => ({ x, y: edge.midY });
      await expectThinLine(page, [at(edge.left - 1), at(edge.left)], at(edge.left - 4), 'edge of the button');
      await expectFocusOutline(page, create, 'button');

      const selected = page.getByRole('tab', { selected: true });
      const [on, off] = [await boxOf(selected), await boxOf(page.getByRole('tab', { selected: false }))];
      const line = { x: on.midX, y: on.bottom - 1 };
      await expectPainted(page, line, { x: on.midX, y: on.bottom - 5 }, 'line of the tab');
      await expectPainted(page, line, { x: off.midX, y: off.bottom - 2 }, 'line against the other tab');
      await expectFocusOutline(page, selected, 'tab');

      await page.getByRole('button', { name: /Mark/ }).focus();
      await page.keyboard.press('Enter');
      const row = page.getByRole('menuitem').first();
      await expect(row).toBeFocused();
      await settled(row);
      const box = await boxOf(row);
      await expectPainted(page, { x: box.left + 1, y: box.midY }, { x: box.left + 5, y: box.midY }, 'row of the menu');
    });

    test('the bars of a case study', async ({ page }) => {
      // The card stays in place while the page scrolls, so a low window never shows its bars
      await page.setViewportSize({ width: 1280, height: 1600 });
      await page.goto('/case-study/budget');
      const bar = page.getByTestId('opinion-bar').first();
      // The card fades and slides in from JavaScript, which `settled` does not see
      await expect.poll(async () => {
        const { midX, midY, top } = await boxOf(bar.locator('.solid-mark'));
        return paintedContrast(page, { x: midX, y: midY }, { x: midX, y: top - 4 });
      }, { message: 'best proposal' }).toBeGreaterThanOrEqual(MARK);
      const { midX, top } = await boxOf(bar.locator('.outlined-mark'));
      await expectThinLine(page, [{ x: midX, y: top - 1 }, { x: midX, y: top }], { x: midX, y: top - 4 }, 'range');
    });

    test('the progress and the dots of the tour', async ({ page }) => {
      await registerUser(page, `forced-tour-${system}-${uniqueId()}@test.com`);
      await page.goto('/onboarding');
      await page.getByRole('button', { name: 'Go to step 3' }).click();
      const progress = await boxOf(page.getByRole('progressbar'));
      await expectPainted(page, { x: progress.left + 40, y: progress.midY }, { x: progress.midX * 2 - progress.left - 40, y: progress.midY }, 'progress');
      for (const step of [1, 3, 5]) {
        const dot = await boxOf(page.getByRole('button', { name: `Go to step ${step}` }).locator('span'));
        await expectPainted(page, { x: dot.midX, y: dot.top }, { x: dot.midX, y: dot.top - 3 }, `dot ${step}`);
      }
    });

    test('the lines, a name and a dot of a chart', async ({ page }) => {
      const show = await openChartProject(page);
      // The whole chart in the window, below the bar at the top
      await page.setViewportSize({ width: 1280, height: 1600 });
      await show(PANELS.spread);
      const panel = await openChart(page, 'Landscape');
      await settled(panel.getByTestId('best-line'));

      for (const measure of ['mean', 'median', 'best']) {
        const { x, y, height } = (await panel.getByTestId(`${measure}-line`).boundingBox())!;
        // Below the axis, where nothing else is drawn: eight rows cross a dash of either pattern
        const points = Array.from({ length: 8 }, (_, row) => [x - 0.5, x + 0.5].map((at) => ({ x: at, y: y + height - 1 - row }))).flat();
        expect(await bestPaintedContrast(page, points, { x: x + 4, y: y + height - 3 }), `${measure} line`).toBeGreaterThanOrEqual(MARK);
      }
      for (const label of ['mean-label', 'axis-label']) {
        const { x, y, width, height } = (await panel.getByTestId(label).first().boundingBox())!;
        const letters = Array.from({ length: Math.floor(width) }, (_, dx) => ({ x: x + dx, y: y + height / 2 }));
        expect(await bestPaintedContrast(page, letters, { x: x - 4, y }), label).toBeGreaterThanOrEqual(MARK);
      }

      // The fifth opinion of the panel stands alone on the axis
      const dot = await boxOf(panel.getByTestId('opinion-dot').nth(4));
      await expectPainted(page, { x: dot.midX, y: dot.midY }, { x: dot.midX, y: dot.top - 4 }, 'dot');
    });

    test('the current section of the documentation', async ({ page }) => {
      await page.goto('/docs');
      const current = page.getByRole('main').getByRole('navigation').locator('[aria-current]');
      await expect(current).toHaveCount(1);
      await settled(current);
      const { left, midY } = await boxOf(current);
      await expectThinLine(page, [{ x: left - 1, y: midY }, { x: left, y: midY }], { x: left - 4, y: midY }, 'edge of the current section');
      await expectFocusOutline(page, current, 'focus on the current section');
    });
  });
}
