import { expect, test } from '@playwright/test';
import { textWidth } from '../src/components/visualizations/measure-labels';
import { mockProject } from './project-app';

// Digits of every width, and in Czech the longest name with its error. At 320 px it has little room.
const MEAN = 24.86;
const MEDIAN = 44.13;
const LANGUAGES = [
  { language: 'en', results: 'Results' },
  { language: 'cs', results: 'Výsledky' },
];

const at = (value: number) => ({ lower: value - 5, peak: value, upper: value + 5, centroid: value });

for (const { language, results } of LANGUAGES) {
  test(`the names at the lines have the width they are placed by in ${language}`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
    await mockProject(page);
    await page.route('**/api/v1/projects/p1/result', (route) =>
      route.fulfill({
        json: {
          best_compromise: at((MEAN + MEDIAN) / 2), arithmetic_mean: at(MEAN), median: at(MEDIAN), max_error: (MEDIAN - MEAN) / 2,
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
      expect.soft(name.drawn, name.text).toBeLessThanOrEqual(textWidth(name.text));
      expect.soft(name.drawn, name.text).toBeGreaterThan(0.93 * textWidth(name.text));
      const crossed = names.filter(({ line }) => line.top < name.top && line.x > name.left && line.x < name.right);
      expect.soft(crossed.map(({ text }) => text), `lines through ${name.text}`).toEqual([]);
    }
  });
}
