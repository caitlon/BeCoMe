import { test, expect, type Page } from '@playwright/test';

import { faded, violationsOf } from './axe';
import { expectMarks, openSignedIn } from './form-helpers';
import { expectDialogOpened } from './helpers';

/** `wcag-audit-forms.spec.ts` for the forms behind a sign-in: axe, and the marks as painted. */

const openDialog = async (page: Page, button: string) => {
  await page.getByRole('button', { name: button }).click();
  await expectDialogOpened(page.getByRole('dialog'));
};

/** How to reach a form, what its empty press marks, and the field whose border is measured. */
const FORMS = [
  {
    name: 'name of the profile',
    path: '/profile',
    open: async (page: Page) => page.getByLabel('First Name').fill(''),
    button: 'Save Changes',
    fields: 'field',
    marked: 'firstName',
  },
  {
    name: 'password of the profile',
    path: '/profile',
    open: async () => {},
    button: 'Update Password',
    fields: '3 fields',
    marked: 'currentPassword',
  },
  {
    name: 'new project',
    path: '/projects',
    open: async (page: Page) => {
      await openDialog(page, 'New Project');
      await page.getByRole('textbox', { name: 'Minimum' }).fill('');
    },
    button: 'Create Project',
    fields: '2 fields',
    marked: 'name',
  },
  {
    name: 'invitation',
    path: '/projects',
    open: async (page: Page) => {
      await page.getByRole('button', { name: 'Project options' }).click();
      await page.getByRole('menuitem', { name: 'Invite Expert' }).click();
      await expectDialogOpened(page.getByRole('dialog'));
    },
    button: 'Invite',
    fields: 'field',
    marked: 'email',
  },
];

for (const theme of ['light', 'dark'] as const) {
  for (const width of [1280, 390]) {
    test.describe(`WCAG Audit: a signed-in form with errors, ${theme} theme, ${width}px`, () => {
      test.use({ viewport: { width, height: 900 } });

      for (const form of FORMS) {
        test(`${form.name}: no violations, and its red border and icon stand out`, async ({ page }) => {
          await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
          await openSignedIn(page, form.path, { withProject: form.name === 'invitation' });
          await form.open(page);
          await page.getByRole('button', { name: form.button, exact: true }).click();
          const strip = page.getByText(`This form can't be sent yet. Check the ${form.fields} marked above.`);
          await expect(strip).toBeVisible();
          // The focus ring would be measured in place of the border.
          await page.locator(`#${form.marked}`).blur();
          await faded(page);

          expect(await violationsOf(page)).toEqual([]);
          await expectMarks(page, strip.locator('..'), form.marked);
        });
      }
    });
  }
}
