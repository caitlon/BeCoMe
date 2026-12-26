import { test, expect, type Locator, type Page } from '@playwright/test';
import { mockApp } from './assistant-app';

const NAME = 'Floodprotectionwithoutasinglebreak'.repeat(3);
const ADDRESS = `${'averyveryverylonglocalpart'.repeat(3)}@example.com`;
const UNIT = 'thousandsofcrowns'.repeat(3).slice(0, 50);

const project = (id: string, name: string) => ({
  id,
  name,
  description: `Ask ${ADDRESS} about it`,
  scale_min: 0,
  scale_max: 100,
  scale_unit: UNIT,
  admin_id: 'e2e-user',
  created_at: '2026-01-01T00:00:00Z',
  member_count: 13,
  is_example: true,
  role: 'admin',
  cursor: id,
});

const INVITATION = {
  id: 'invitation',
  project_id: 'invited',
  project_name: NAME,
  project_description: ADDRESS,
  project_scale_min: 0,
  project_scale_max: 100,
  project_scale_unit: UNIT,
  inviter_email: ADDRESS,
  inviter_first_name: 'Iva',
  current_experts_count: 2,
  invited_at: '2026-01-01T00:00:00Z',
};

const PROJECTS = [project('long', NAME), project('short', 'Budget')];

const WORDS = {
  en: { create: 'New Project', options: 'Project options', invitations: /Invitations/, decline: 'Decline', accept: 'Accept Invitation' },
  cs: { create: 'Nový projekt', options: 'Možnosti projektu', invitations: /Pozvánky/, decline: 'Odmítnout', accept: 'Přijmout pozvánku' },
};

async function openProjects(page: Page, language: 'en' | 'cs') {
  await mockApp(page, (route) => route.abort());
  await page.route('**/api/v1/projects?*', (route) => route.fulfill({ json: PROJECTS }));
  await page.route('**/api/v1/invitations', (route) => route.fulfill({ json: [INVITATION] }));
  await page.addInitScript((chosen) => localStorage.setItem('become-language', chosen), language);
  await page.goto('/projects');
  await expect(page.getByRole('link', { name: 'Budget' })).toBeVisible();
}

const sidewaysScroll = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

/** Whether the whole control is on the screen once scrolled to, and inside the card it stands in. */
async function isWhole(control: Locator) {
  await control.scrollIntoViewIfNeeded();
  return control.evaluate((element) => {
    const box = element.getBoundingClientRect();
    const around = element.closest('li')?.getBoundingClientRect() ?? new DOMRect(0, 0, innerWidth, innerHeight);
    const left = Math.max(0, around.left);
    const right = Math.min(document.documentElement.clientWidth, around.right);
    return box.left >= left && box.right <= right && box.top >= 0 && box.bottom <= innerHeight;
  });
}

for (const [width, height] of [[320, 256], [390, 844], [844, 390]]) {
  for (const language of ['en', 'cs'] as const) {
    test(`the projects page fits ${width}x${height} in ${language}`, async ({ page }) => {
      const words = WORDS[language];
      await page.setViewportSize({ width, height });
      await openProjects(page, language);

      expect(await sidewaysScroll(page)).toBe(0);
      expect(await isWhole(page.getByRole('button', { name: words.create }))).toBe(true);
      const descriptions = page.getByText(ADDRESS);
      await expect(descriptions).toHaveCount(PROJECTS.length);
      for (const description of await descriptions.all()) {
        expect(await description.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
      }
      const options = page.getByRole('button', { name: words.options });
      await expect(options).toHaveCount(PROJECTS.length);
      for (const option of await options.all()) {
        expect(await isWhole(option)).toBe(true);
        const box = await option.boundingBox();
        expect(Math.min(box?.width ?? 0, box?.height ?? 0)).toBeGreaterThanOrEqual(24);
      }

      await page.getByRole('tab', { name: words.invitations }).click();
      expect(await isWhole(page.getByRole('button', { name: words.decline }))).toBe(true);
      expect(await isWhole(page.getByRole('button', { name: words.accept }))).toBe(true);
      expect(await sidewaysScroll(page)).toBe(0);
    });
  }
}

test('a press at the empty part of a card opens its project', async ({ page }) => {
  await openProjects(page, 'en');
  const card = page.locator('#project-short');
  const box = await card.boundingBox();
  expect(box).not.toBeNull();

  // Under the last row, where no text and no control stands.
  await card.click({ position: { x: box!.width / 2, y: box!.height - 12 } });

  await expect(page).toHaveURL('/projects/short');
});

for (const language of ['en', 'cs'] as const) {
  test(`each card is named after its project in ${language}`, async ({ page }) => {
    const words = WORDS[language];
    await openProjects(page, language);
    const projects = page.getByRole('tabpanel').getByRole('list');
    await expect(projects.getByRole('listitem')).toHaveCount(PROJECTS.length);

    for (const [index, { name }] of PROJECTS.entries()) {
      const card = projects.getByRole('listitem').nth(index);
      await expect(card.getByRole('heading', { level: 2 })).toHaveAccessibleName(name);
      await expect(card.getByRole('button')).toHaveAccessibleName(`${words.options}: ${name}`);
    }

    await page.getByRole('tab', { name: words.invitations }).click();
    const invitation = page.getByRole('tabpanel').getByRole('list').getByRole('listitem');
    await expect(invitation).toHaveCount(1);
    await expect(invitation.getByRole('heading', { level: 2 })).toHaveAccessibleName(NAME);
    await expect(invitation.getByRole('button').first()).toHaveAccessibleName(`${words.decline}: ${NAME}`);
    await expect(invitation.getByRole('button').last()).toHaveAccessibleName(`${words.accept}: ${NAME}`);
  });
}
