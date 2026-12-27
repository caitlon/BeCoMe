import { type Page } from '@playwright/test';

import { createProjectAndNavigate, registerUser, uniqueId } from './helpers';

/** Lower, peak and upper of each opinion, on a scale from 0 to 100. */
type Panel = [number, number, number][];

export const PANELS = {
  spread: [[40, 45, 50], [37, 42, 47], [37, 40, 48], [33, 38, 43], [10, 14, 20], [6, 8, 11], [5, 7, 9]],
  agreeing: [[45, 50, 55], [45, 50, 55], [44, 50, 56]],
  atTheStart: [[0, 1, 3], [0, 2, 4], [1, 3, 8]],
  atTheEnd: [[95, 98, 100], [92, 97, 99], [97, 99, 100]],
} satisfies Record<string, Panel>;

const centroid = (t: number[]) => (t[0] + t[1] + t[2]) / 3;
const number = (t: number[]) => ({ lower: t[0], peak: t[1], upper: t[2], centroid: centroid(t) });

/** What the API would answer for the opinions of a panel. */
function answer(panel: Panel) {
  const mean = [0, 1, 2].map((i) => panel.reduce((sum, t) => sum + t[i], 0) / panel.length);
  const sorted = [...panel].sort((a, b) => centroid(a) - centroid(b));
  const middle = Math.floor(sorted.length / 2);
  // Every panel here has an odd number of opinions
  const median = sorted[middle];
  const best = mean.map((value, i) => (value + median[i]) / 2);
  const at = '2026-12-26T10:00:00Z';
  return {
    opinions: panel.map((t, i) => ({
      id: `o${i}`, user_id: `u${i}`, user_email: null, user_first_name: 'Expert', user_last_name: `${i + 1}`,
      position: 'Analyst', lower_bound: t[0], peak: t[1], upper_bound: t[2], centroid: centroid(t), created_at: at, updated_at: at,
    })),
    result: {
      best_compromise: number(best), arithmetic_mean: number(mean), median: number(median),
      max_error: Math.abs(centroid(mean) - centroid(median)) / 2, num_experts: panel.length, agreement_level: 'high',
      likert_value: null, likert_decision: null, likert_recommendation: null, calculated_at: at,
    },
  };
}

/** Open a new project whose opinions and result are those of a panel. The returned function shows another one. */
export async function openChartProject(page: Page) {
  let shown: Panel = PANELS.spread;
  await registerUser(page, `charts-${uniqueId()}@test.com`, 'Mark', 'Reader');
  await createProjectAndNavigate(page, 'Charts');
  await page.route(/\/api\/v1\/projects\/[^/]+\/(opinions|result)$/, (route) => {
    const { opinions, result } = answer(shown);
    return route.fulfill({ json: route.request().url().endsWith('result') ? result : opinions });
  });

  return async (panel: Panel) => {
    shown = panel;
    await page.reload();
    const narrow = page.viewportSize()!.width < 768;
    if (narrow) await page.getByRole('tab', { name: 'Results' }).click();
  };
}

/** Select a chart and return its panel. */
export async function openChart(page: Page, name: 'Landscape' | 'Triangle' | 'Centroid') {
  await page.getByRole('tab', { name }).click();
  return page.getByRole('tabpanel', { name });
}
