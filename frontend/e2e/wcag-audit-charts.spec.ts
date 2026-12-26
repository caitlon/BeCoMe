import { test, expect, type Locator } from '@playwright/test';

import { openChart, openChartProject, PANELS } from './chart-panel';
import { boxOf, contrastAround, contrastWithin, paintedContrast, settled } from './contrast';

/**
 * The three charts of a result, which axe cannot judge: how large their text is painted, the contrast of their
 * marks, whether the names beside the lines stay apart, and the dots of the centroid chart from the keyboard.
 */

const CHARTS = ['Landscape', 'Triangle', 'Centroid'] as const;
const MEASURES = ['mean', 'median', 'best'] as const;

/** The size each text is painted at: inside a drawing, the font size times the scale of the drawing. */
const paintedSizes = (panel: Locator) =>
  panel.evaluate((root) =>
    [...root.querySelectorAll('*')]
      .filter((element) => !element.closest('title, desc, .sr-only, style'))
      .filter((element) => [...element.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim()))
      .map((element) => {
        const drawing = element.closest('svg');
        const scale = drawing ? drawing.getBoundingClientRect().width / drawing.viewBox.baseVal.width : 1;
        return { text: element.textContent, size: Number.parseFloat(getComputedStyle(element).fontSize) * scale };
      }),
  );

for (const theme of ['light', 'dark'] as const) {
  test.describe(`Result charts: ${theme}`, () => {
    test.beforeEach(async ({ page }) => {
      test.setTimeout(60_000);
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
    });

    test('text and marks on a phone', async ({ page }) => {
      const show = await openChartProject(page);
      await page.setViewportSize({ width: 390, height: 844 });
      await show(PANELS.spread);

      const bar = page.getByRole('progressbar');
      expect(await contrastWithin(bar, 'borderTopColor'), 'track of the agreement').toBeGreaterThanOrEqual(3);
      expect(await contrastAround(bar.locator('div'), 'backgroundColor'), 'bar of the agreement').toBeGreaterThanOrEqual(3);

      for (const name of CHARTS) {
        const panel = await openChart(page, name);
        if (name === 'Triangle') await panel.getByRole('checkbox').click();
        await settled(panel.getByTestId('best-line'));

        const texts = await paintedSizes(panel);
        expect(texts.length, name).toBeGreaterThanOrEqual(4);
        for (const { text, size } of texts) expect(size, `${name}: ${text}`).toBeGreaterThanOrEqual(10);

        for (const measure of MEASURES) {
          expect(await contrastWithin(panel.getByTestId(`${measure}-line`), 'stroke'), `${name}: ${measure} line`).toBeGreaterThanOrEqual(3);
          expect(await contrastWithin(panel.getByTestId(`${measure}-label`), 'fill'), `${name}: ${measure} name`).toBeGreaterThanOrEqual(4.5);
        }
        const axis = panel.locator('svg line:not([data-testid])').first();
        expect(await contrastWithin(axis, 'stroke'), `${name}: axis`).toBeGreaterThanOrEqual(3);

        const mark = {
          Landscape: () => contrastWithin(panel.getByTestId('opinion-dot').first(), 'fill'),
          Triangle: () => contrastWithin(panel.getByTestId('opinion-triangle').first(), 'stroke'),
          Centroid: () => contrastAround(panel.getByRole('button').first().locator('.solid-mark'), 'backgroundColor'),
        }[name];
        expect(await mark(), `${name}: opinion`).toBeGreaterThanOrEqual(3);
      }
    });

    test('the names of the measures stay apart', async ({ page }) => {
      const show = await openChartProject(page);

      for (const width of [390, 1280]) {
        await page.setViewportSize({ width, height: 844 });
        for (const [panelName, opinions] of Object.entries(PANELS)) {
          await show(opinions);
          for (const name of CHARTS) {
            const panel = await openChart(page, name);
            const what = `${name}, ${panelName}, ${width} px`;
            // Retried: the drawing takes the width of its card only once it is on the page
            await expect(async () => {
              const drawing = (await panel.locator('svg[viewBox]').first().boundingBox())!;
              // The box of the letters: Playwright's own would take in the halo of card colour around them
              const boxes = await Promise.all(MEASURES.map((m) =>
                panel.getByTestId(`${m}-label`).evaluate((name) => name.getBoundingClientRect().toJSON() as DOMRect),
              ));
              boxes.forEach((box, i) => {
                expect(box.x, what).toBeGreaterThanOrEqual(drawing.x - 0.5);
                expect(box.x + box.width, what).toBeLessThanOrEqual(drawing.x + drawing.width + 0.5);
                for (const other of boxes.slice(i + 1)) {
                  const apart = box.x + box.width <= other.x || other.x + other.width <= box.x
                    || box.y + box.height <= other.y || other.y + other.height <= box.y;
                  expect(apart, `${what}: ${JSON.stringify([box, other])}`).toBe(true);
                }
              });
            }).toPass({ timeout: 5_000 });
          }
        }
      }
    });

    test('the centroid chart from the keyboard', async ({ page }) => {
      const show = await openChartProject(page);
      await show(PANELS.spread);
      const panel = await openChart(page, 'Centroid');
      const dots = panel.getByRole('figure').getByRole('button');
      await expect(dots).toHaveCount(PANELS.spread.length);

      await panel.focus();
      await page.keyboard.press('Tab');
      await expect(dots.first()).toBeFocused();
      await dots.first().scrollIntoViewIfNeeded();
      await settled(dots.first());
      const { left, midY } = await boxOf(dots.first());
      expect(await paintedContrast(page, { x: left - 1, y: midY }, { x: left - 5, y: midY }), 'ring').toBeGreaterThanOrEqual(3);

      for (const [key, index] of [['ArrowRight', 1], ['ArrowRight', 2], ['ArrowLeft', 1], ['End', 6], ['Home', 0]] as const) {
        await page.keyboard.press(key);
        await expect(dots.nth(index)).toBeFocused();
      }
      await page.keyboard.press('Tab');
      await expect(panel.getByRole('figure').locator(':focus')).toHaveCount(0);
    });

    test('the details of a dot under the pointer', async ({ page }) => {
      const show = await openChartProject(page);
      await show(PANELS.spread);
      const panel = await openChart(page, 'Centroid');
      const details = panel.getByTestId('opinion-details');

      await panel.getByRole('figure').getByRole('button').last().hover();
      await expect(details).toContainText('Expert 1');
      const box = (await details.boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 20 });
      await expect(details).toContainText('Expert 1');

      await page.keyboard.press('Escape');
      await expect(details).toHaveCount(0);
    });
  });
}
