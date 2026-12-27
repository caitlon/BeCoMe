import { expect, test } from '@playwright/test';
import { textWidth } from '../src/components/visualizations/measure-labels';
import { mockProject } from './project-app';

const RESULTS = [
  { mean: 26.87, median: 49.15, why: 'every digit' },
  { mean: 24, median: 44, why: 'little room for the longest name with its error' },
];
// Chromium on Linux draws each character in whole pixels
const ROUNDING = 3;
const LANGUAGES = [
  { language: 'en', results: 'Results' },
  { language: 'cs', results: 'Výsledky' },
];

const at = (value: number) => ({ lower: value - 5, peak: value, upper: value + 5, centroid: value });

for (const { language, results } of LANGUAGES) for (const { mean, median, why } of RESULTS) {
  test(`the names at the lines have the width they are placed by in ${language}: ${why}`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
    await mockProject(page);
    await page.route('**/api/v1/projects/p1/result', (route) =>
      route.fulfill({
        json: {
          best_compromise: at((mean + median) / 2), arithmetic_mean: at(mean), median: at(median), max_error: (median - mean) / 2,
          num_experts: 5, agreement_level: 'moderate', likert_value: null, likert_decision: null, likert_recommendation: null,
          calculated_at: '2026-01-01T00:00:00Z',
        },
      }),
    );
    await page.goto('/projects/p1');
    await page.getByRole('tab', { name: results, exact: true }).click();
    await expect(page.getByTestId('best-label')).toContainText('±');
    await page.evaluate(() => document.fonts.ready);

    const names = await Promise.all(
      ['mean', 'median', 'best'].map(async (measure) => ({
        ...(await page.getByTestId(`${measure}-label`).evaluate((element: SVGTextElement) => {
          const { left, right, top } = element.getBoundingClientRect();
          return { left, right, top, text: element.textContent, drawn: element.getComputedTextLength() };
        })),
        line: await page.getByTestId(`${measure}-line`).evaluate((element) => {
          const { left, right, top } = element.getBoundingClientRect();
          return { x: (left + right) / 2, top };
        }),
      })),
    );

    for (const name of names) {
      expect.soft(name.drawn, name.text).toBeLessThanOrEqual(textWidth(name.text) + ROUNDING);
      expect.soft(name.drawn, name.text).toBeGreaterThan(0.93 * textWidth(name.text));
      const crossed = names.filter(({ line }) => line.top < name.top && line.x > name.left && line.x < name.right);
      expect.soft(crossed.map(({ text }) => text), `lines through ${name.text}`).toEqual([]);
    }
  });
}
