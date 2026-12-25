import { test, expect, type Page } from '@playwright/test';
import { createProjectAndNavigate, expectDialogOpened, registerUser, uniqueId } from './helpers';

// One word as long as the forms accept: nothing in it offers a place to break the line.
const PROJECT = 'W'.repeat(255);
const MEMBER = { first: 'M'.repeat(100), last: 'N'.repeat(100) };

// The last one is a phone on its side, lower than every dialog here.
const SIZES = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
  { width: 320, height: 568 },
  { width: 844, height: 390 },
];

type Opener = (page: Page, czech: boolean) => Promise<void>;

const openProject = async (page: Page) => {
  await page.goto('/projects');
  await page.getByRole('link', { name: PROJECT }).click();
};

const DIALOGS: Record<string, Opener> = {
  'new project': async (page, czech) => {
    await page.goto('/projects');
    await page.getByRole('button', { name: czech ? 'Nový projekt' : 'New Project' }).click();
  },
  'deletion of a project': async (page, czech) => {
    await openProject(page);
    await page.getByRole('button', { name: czech ? 'Smazat' : 'Delete', exact: true }).click();
  },
  invitation: async (page, czech) => {
    await openProject(page);
    await page.getByRole('button', { name: czech ? 'Pozvat experty' : 'Invite Experts' }).click();
  },
  'deletion of the account': async (page, czech) => {
    // Opened on a phone, where the list of the members is the tightest.
    await page.setViewportSize(SIZES[1]);
    await page.goto('/profile');
    await page.getByRole('button', { name: czech ? 'Smazat účet' : 'Delete Account' }).click();
    await page.getByRole('combobox').click();
    const member = page.getByRole('option').last();
    await expect(member).toContainText(MEMBER.last);
    await expect(member).toBeInViewport({ ratio: 1 });
    expect(await member.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    await member.click();
    await expect(page.getByRole('listbox')).toBeHidden();
  },
};

for (const [name, open] of Object.entries(DIALOGS)) {
  test(`the dialog of the ${name} holds the longest names and scrolls on a low screen`, async ({ page }) => {
    test.slow(); // Four sizes in two languages, after a sign-up.
    await registerUser(page, `dialog-fit-${uniqueId()}@test.com`);
    await createProjectAndNavigate(page, PROJECT);
    // One more member, so that the account's deletion offers somebody to take the project over.
    await page.route('**/api/v1/projects/*/members', async (route) => {
      const response = await route.fetch();
      const [owner] = await response.json();
      const other = { ...owner, user_id: 'other', first_name: MEMBER.first, last_name: MEMBER.last, role: 'expert' };
      await route.fulfill({ response, json: [owner, other] });
    });

    for (const language of ['en', 'cs']) {
      await page.evaluate((value) => localStorage.setItem('become-language', value), language);
      await open(page, language === 'cs');
      const dialog = page.getByRole('dialog');
      await expectDialogOpened(dialog);

      for (const size of SIZES) {
        await page.setViewportSize(size);
        const where = `${language}, ${size.width} x ${size.height}`;
        await expect
          .poll(async () => {
            const box = (await dialog.boundingBox())!;
            return box.x >= 0 && box.y >= 0 && box.x + box.width <= size.width && box.y + box.height <= size.height;
          }, where)
          .toBe(true);
        expect(await dialog.evaluate((element) => element.scrollWidth - element.clientWidth), where).toBe(0);
        for (const button of await dialog.getByRole('button').all()) {
          await button.scrollIntoViewIfNeeded();
          await expect(button, where).toBeInViewport({ ratio: 1 });
        }
      }
    }
  });
}
