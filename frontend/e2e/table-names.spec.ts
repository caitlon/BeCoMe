import { test, expect, type Page } from '@playwright/test';
import { USER } from './assistant-app';
import { mockProject } from './project-app';

const AT = '2026-01-01T00:00:00Z';
const member = (id: string, first: string, last: string, role: string) => ({
  user_id: id, email: `${first.toLowerCase()}@example.org`, first_name: first, last_name: last, photo_url: null, role, joined_at: AT,
});
const MEMBERS = [
  member(USER.id, USER.first_name, USER.last_name, 'admin'),
  member('u2', 'Jana', 'Svobodova', 'expert'),
  member('u3', 'Petr', 'Novak', 'expert'),
];
const INVITATION = {
  id: 'i1', project_id: 'p1', project_name: 'Budget', invitee_id: 'u4', invitee_email: 'lucie@example.org',
  invitee_first_name: 'Lucie', invitee_last_name: 'Vesela', created_at: AT,
};
const opinion = (id: string, user: (typeof MEMBERS)[number]) => ({
  id, user_id: user.user_id, user_email: user.email, user_first_name: user.first_name, user_last_name: user.last_name,
  position: 'Analyst', lower_bound: 40, peak: 45, upper_bound: 50, centroid: 45, created_at: AT, updated_at: AT,
});

const WORDS = {
  en: {
    opinions: 'Expert opinions table', teamTable: 'Team members table', team: 'Team', calculations: 'Supporting calculations',
    mean: 'Arithmetic Mean (Γ)', bounds: ['Lower', 'Peak', 'Upper'], waiting: 'Awaiting response', study: /^Expert Opinions: /,
  },
  cs: {
    opinions: 'Tabulka expertních názorů', teamTable: 'Tabulka členů týmu', team: 'Tým', calculations: 'Pomocné výpočty',
    mean: 'Aritmetický průměr (Γ)', bounds: ['Dolní', 'Vrchol', 'Horní'], waiting: 'Čeká na odpověď', study: /^Expertní názory: /,
  },
} as const;

const RESULT = {
  max_error: 0, num_experts: 2, agreement_level: 'high', likert_value: null, likert_decision: null,
  likert_recommendation: null, calculated_at: AT,
};

async function openProject(page: Page, language: 'en' | 'cs', values?: Record<string, unknown>) {
  await mockProject(page);
  const answers = {
    members: MEMBERS,
    invitations: [INVITATION],
    opinions: [opinion('o1', MEMBERS[0]), opinion('o2', MEMBERS[1])],
    ...(values && { result: { ...RESULT, ...values } }),
  };
  for (const [part, json] of Object.entries(answers)) {
    await page.route(`**/api/v1/projects/p1/${part}`, (route) => route.fulfill({ json }));
  }
  await page.addInitScript((chosen) => localStorage.setItem('become-language', chosen), language);
  await page.goto('/projects/p1');
  await expect(page.getByRole('heading', { level: 1, name: 'Budget' })).toBeVisible();
}

for (const language of ['en', 'cs'] as const) {
  const words = WORDS[language];

  test(`the rows of a project are headed by the people in ${language}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await openProject(page, language);

    await expect(page.getByRole('table', { name: words.opinions })).toMatchAriaSnapshot(`
      - rowgroup:
        - row:
          - rowheader "Jana Svobodova Analyst"
        - row:
          - rowheader "Petr Novak ${words.waiting}"
    `);
    const team = page.getByRole('table', { name: words.teamTable });
    for (const name of ['Ada Tester', 'Jana Svobodova', 'Petr Novak', 'Lucie Vesela']) {
      await expect(team.getByRole('rowheader', { name, exact: true })).toHaveCount(1);
    }
    // Both tables fit here, and a table that does not scroll is no Tab stop.
    await expect(page.getByRole('region', { name: words.opinions })).toHaveCount(0);
    await expect(page.getByRole('region', { name: words.teamTable })).toHaveCount(0);
  });

  test(`the values of the mean are read with their names in ${language}`, async ({ page }) => {
    await openProject(page, language);
    await page.getByRole('button', { name: words.calculations }).click();

    const card = page.getByRole('heading', { name: words.mean }).locator('../..');
    const [lower, peak, upper] = words.bounds;
    await expect(card).toMatchAriaSnapshot(`
      - heading "${words.mean}"
      - text: "/${lower}: 40\\\\.00 ?${peak}: 45\\\\.00 ?${upper}: 50\\\\.00 ?Centroid: 45\\\\.00/"
    `);
  });

  test(`the names of long values do not widen the page in ${language}`, async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 800 });
    const long = { lower: 4e12, peak: 4.5e12, upper: 5e12, centroid: 4.5e12 };
    await openProject(page, language, { best_compromise: long, arithmetic_mean: long, median: long });
    await page.getByRole('button', { name: words.calculations }).click();
    await expect(page.getByRole('heading', { name: words.mean })).toBeVisible();

    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
  });

  test(`a team wider than a phone is scrolled with the keys in ${language}`, async ({ page, browserName }) => {
    test.skip(browserName === 'firefox', 'headless Firefox on CI does not focus the page');
    await page.setViewportSize({ width: 390, height: 844 });
    await openProject(page, language);
    const tab = page.getByRole('tab', { name: words.team, exact: true });
    await tab.click();

    const area = page.getByRole('region', { name: words.teamTable });
    await expect(area).toBeVisible();
    // The panel of the tab is a stop of its own, and the table follows it.
    await tab.press('Tab');
    await page.keyboard.press('Tab');
    await expect(area).toBeFocused();
    await expect(area).not.toHaveCSS('box-shadow', 'none');

    // An arrow pressed by Playwright scrolls nothing in WebKit, not even the page.
    if (browserName === 'webkit') return;
    await page.keyboard.press('ArrowRight');
    await expect.poll(() => area.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
  });

  test(`the roles of a case study head their rows in ${language}`, async ({ page }) => {
    await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'signed out' } }));
    await page.addInitScript((chosen) => localStorage.setItem('become-language', chosen), language);
    await page.goto('/case-study/budget');

    const table = page.getByRole('table', { name: words.study });
    await expect(table.getByRole('rowheader', { name: 'Chairman', exact: true })).toBeVisible();
    await expect(table.getByRole('rowheader')).toHaveCount(22);
  });
}
