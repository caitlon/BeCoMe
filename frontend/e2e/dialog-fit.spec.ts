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
    await page.goto('/profile');
    await page.getByRole('button', { name: czech ? 'Smazat účet' : 'Delete Account' }).click();
    const list = page.getByRole('combobox');
    const member = page.getByRole('option').last();
    for (const size of SIZES) {
      await page.setViewportSize(size);
      await list.click();
      await expect(member).toContainText(MEMBER.last);
      // Repeated, because the arrows that a scroll brings into the list take room from it. On the
      // smallest screen one such name is a little higher than the room between them, hence the 0.9.
      await expect(async () => {
        await member.scrollIntoViewIfNeeded();
        await expect(member, `${size.width} x ${size.height}`).toBeInViewport({ ratio: 0.9, timeout: 500 });
      }).toPass({ timeout: 5000 });
      expect(await member.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
      await member.click();
      await expect(page.getByRole('listbox')).toBeHidden();
    }
    // The name gives way inside the closed list, the arrow does not.
    expect((await list.locator('svg').boundingBox())?.width).toBe(16);
  },
};

for (const [name, open] of Object.entries(DIALOGS)) {
  test(`the dialog of the ${name} holds the longest names and scrolls on a low screen`, async ({ page }) => {
    test.slow(); // Four sizes in two languages, after a sign-up.
    await registerUser(page, `dialog-fit-${uniqueId()}@test.com`);
    await createProjectAndNavigate(page, PROJECT);
    // More members, so that the account's deletion offers somebody to take the project over.
    await page.route('**/api/v1/projects/*/members', async (route) => {
      const response = await route.fetch();
      const [owner] = await response.json();
      const others = ['a', 'b', 'c'].map((user_id) => ({
        ...owner,
        user_id,
        first_name: MEMBER.first,
        last_name: MEMBER.last,
        role: 'expert',
      }));
      await route.fulfill({ response, json: [owner, ...others] });
    });

    for (const language of ['en', 'cs']) {
      await page.evaluate((value) => localStorage.setItem('become-language', value), language);
      await open(page, language === 'cs');
      const dialog = page.getByRole('dialog');
      await expectDialogOpened(dialog);
      const projectName = dialog.getByText(PROJECT);
      await expect(projectName).toHaveCount(name === 'new project' ? 0 : 1);

      for (const size of SIZES) {
        await page.setViewportSize(size);
        const where = `${language}, ${size.width} x ${size.height}`;
        await expect
          .poll(async () => {
            const box = (await dialog.boundingBox())!;
            return box.x >= 0 && box.y >= 0 && box.x + box.width <= size.width && box.y + box.height <= size.height;
          }, where)
          .toBe(true);
        for (const box of [dialog, ...(await projectName.all())]) {
          // The name is not cut inside a box of its own either. An inline one has no box to cut it.
          const cut = await box.evaluate((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth);
          expect(cut, where).toBe(false);
        }
        for (const button of await dialog.getByRole('button').all()) {
          await button.scrollIntoViewIfNeeded();
          await expect(button, where).toBeInViewport({ ratio: 1 });
        }
      }
    }
  });
}
