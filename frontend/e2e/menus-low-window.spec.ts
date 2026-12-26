import { test, expect, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';

/** A dropdown menu that is taller than the window scrolls, so its last entry is within reach. */

const AT = '2026-01-01T00:00:00Z';
const VALUE = { lower: 1, peak: 2, upper: 3, centroid: 2 };
const PROJECT = {
  id: 'p1', cursor: 'p1', name: 'Budget', description: null, scale_min: 0, scale_max: 5, scale_unit: 'points',
  admin_id: 'e2e-user', created_at: AT, member_count: 1, is_example: true, role: 'admin',
};
const ANSWERS = {
  'projects?*': [PROJECT],
  invitations: [],
  'projects/p1': PROJECT,
  'projects/p1/members': [],
  'projects/p1/invitations': [],
  'projects/p1/opinions': [
    {
      id: 'o1', user_id: 'e2e-user', user_email: null, user_first_name: 'Ada', user_last_name: 'Tester', position: '',
      lower_bound: 1, peak: 2, upper_bound: 3, centroid: 2, created_at: AT, updated_at: AT,
    },
  ],
  'projects/p1/result': {
    best_compromise: VALUE, arithmetic_mean: VALUE, median: VALUE, max_error: 0, num_experts: 1, agreement_level: 'high',
    likert_value: null, likert_decision: null, likert_recommendation: null, calculated_at: AT,
  },
};

// Each window is lower than its menu. The account menu belongs to the wide layout.
const MENUS = [
  { path: '/projects', button: 'Project options: Budget', last: 'Delete Project', size: { width: 320, height: 256 } },
  { path: '/projects/p1', button: 'Export', last: 'CSV', size: { width: 320, height: 174 } },
  { path: '/projects', button: 'Ada Tester', last: 'Sign Out', size: { width: 1280, height: 126 } },
];

// Firefox leaves the last pixels of an entry that is partly in view.
const IN_SIGHT = { ratio: 0.7 };

async function openMenu(page: Page, { path, button, last, size }: (typeof MENUS)[number]) {
  await page.setViewportSize(size);
  await mockApp(page, (route) => route.abort());
  for (const [part, json] of Object.entries(ANSWERS)) {
    await page.route(`**/api/v1/${part}`, (route) => route.fulfill({ json }));
  }
  await page.goto(path);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  if (path === '/projects/p1') await page.getByRole('tab', { name: 'Results' }).click();
  // In the middle of the window the room above and below the button is the same on every run.
  await page.getByRole('button', { name: button }).evaluate((element) => {
    const { top, height } = element.getBoundingClientRect();
    window.scrollBy(0, top + height / 2 - window.innerHeight / 2);
    element.focus({ preventScroll: true });
  });
  await page.keyboard.press('Enter');
  const menu = page.getByRole('menu');
  await expect(menu).toBeVisible();
  return { menu, last: menu.getByRole('menuitem', { name: last }) };
}

for (const menu of MENUS) {
  test(`the last entry of "${menu.button}" is reached by keys and by wheel in a low window`, async ({ page }) => {
    const { menu: opened, last } = await openMenu(page, menu);
    expect(await opened.evaluate((element) => element.scrollHeight - element.clientHeight)).toBeGreaterThan(0);

    await page.keyboard.press('End');
    await expect(last).toBeFocused();
    await expect(last).toBeInViewport(IN_SIGHT);

    const first = opened.getByRole('menuitem').first();
    await page.keyboard.press('Home');
    await expect(first).toBeFocused();
    await expect(async () => {
      await page.keyboard.press('ArrowDown');
      await expect(last).toBeFocused({ timeout: 100 });
    }).toPass();
    await expect(last).toBeInViewport(IN_SIGHT);

    await page.keyboard.press('Home');
    await expect(first).toBeFocused();
    await opened.hover({ position: { x: 20, y: 20 } });
    await page.mouse.wheel(0, 600);
    await expect(last).toBeInViewport(IN_SIGHT);
  });
}
