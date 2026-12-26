import { test, expect, type Page } from '@playwright/test';

import { listenToTheFocus, openSignedIn, tabAndType } from './form-helpers';
import { expectDialogOpened, TEST_PASSWORD } from './helpers';

/**
 * What the forms of a signed-in person say, and when, to a person at the keyboard: the name and the
 * password of the profile, a new project and an invitation.
 */

const STRIP = /This form can't be sent yet/;
const stopped = (fields: string) => `This form can't be sent yet. Check the ${fields} marked above.`;
const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';

/** Answers one endpoint, over whatever answered it before. */
const answer = (page: Page, endpoint: string, status: number, json: object = {}) =>
  page.route(`**/api/v1/${endpoint}`, (route) => route.fulfill({ status, json }));

const refuse = (page: Page, endpoint: string, status: number, code?: string) =>
  answer(page, endpoint, status, { detail: 'Refused', code });

async function emptyField(page: Page) {
  await page.keyboard.press('ControlOrMeta+a');
  await page.keyboard.press('Backspace');
}

test.describe('The name in the profile', () => {
  const firstName = (page: Page) => page.getByLabel('First Name');
  const save = (page: Page) => page.getByRole('button', { name: 'Save Changes' });

  test('shows a missing name, then keeps a refusal above the button until the name changes', async ({ page }) => {
    await openSignedIn(page, '/profile');
    await refuse(page, 'users/me', 409);
    await expect(page.getByText('Fields marked * are required.')).toBeVisible();
    await firstName(page).focus();
    await emptyField(page);
    // The focus leaves the field on the way to the button, and the error speaks for that alone.
    await save(page).focus();
    await expect(page.getByRole('alert')).toHaveText('First name is required');
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(firstName(page)).toBeFocused();
    expect(await heard()).toEqual(['First name is required']);
    await expect(page.getByText(stopped('field'))).toBeVisible();

    await page.keyboard.type('Grace');
    await expect(page.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    const refused = page.getByRole('alert');
    await expect(refused).toHaveText('Failed to update profile');
    await expect(firstName(page)).toBeFocused();
    await page.keyboard.type('x');
    await expect(refused).toHaveCount(0);

    await answer(page, 'users/me', 200, { id: 'u1', first_name: 'Gracex', last_name: '' });
    await page.keyboard.press('Enter');

    await expect(page.getByText('Profile updated', { exact: true }).first()).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Gracex', level: 1 })).toBeVisible();
  });

  test('tells a save that fails after the person has left in a toast', async ({ page }) => {
    await openSignedIn(page, '/profile');
    let fail = () => {};
    await page.route('**/api/v1/users/me', async (route) => {
      await new Promise<void>((resolve) => {
        fail = resolve;
      });
      await route.fulfill({ status: 503, json: { detail: 'Down' } });
    });
    const sent = page.waitForRequest('**/api/v1/users/me');
    await save(page).focus();
    await page.keyboard.press('Enter');
    await sent;

    await page.getByRole('link', { name: 'Projects' }).first().focus();
    await page.keyboard.press('Enter');
    // The profile stays on screen until the next page is ready.
    await expect(page.getByRole('heading', { name: 'Projects', level: 1 })).toBeVisible();
    fail();

    await expect(page.getByRole('listitem').filter({ hasText: UNAVAILABLE })).toBeVisible();
  });

  test('breaks a name and an address of one word on a phone of 320 px', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    const name = 'M'.repeat(100);
    const email = `${'a'.repeat(64)}@${'b'.repeat(60)}.com`;
    await openSignedIn(page, '/profile', { user: { first_name: name, last_name: name, email } });
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();

    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  });
});

test.describe('The password in the profile', () => {
  const current = (page: Page) => page.getByLabel('Current Password');
  const update = (page: Page) => page.getByRole('button', { name: 'Update Password' });

  test('shows all three fields, and tells a wrong current password at its field once', async ({ page }) => {
    await openSignedIn(page, '/profile');
    await refuse(page, 'users/me/password', 400, 'current_password_incorrect');
    await update(page).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(current(page)).toBeFocused();
    expect(await heard()).toEqual(['Password is required']);
    await expect(page.getByText(stopped('3 fields'))).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.keyboard.type(TEST_PASSWORD);
    await tabAndType(page, page.getByLabel('New Password', { exact: true }), `${TEST_PASSWORD}new`);
    await tabAndType(page, page.getByLabel('Confirm New Password'), `${TEST_PASSWORD}new`);
    await expect(page.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText('Current password is incorrect');
    await expect(page.getByRole('alert')).toHaveCount(1);
    await expect(current(page)).toHaveAccessibleDescription('Current password is incorrect');
    await expect(current(page)).toHaveAttribute('aria-invalid', 'true');
    await expect(page.getByText(STRIP)).toHaveCount(0);
  });

  test('says above its button that the service is down, without a toast', async ({ page }) => {
    await openSignedIn(page, '/profile');
    await refuse(page, 'users/me/password', 503);
    await current(page).focus();
    await page.keyboard.type(TEST_PASSWORD);
    await tabAndType(page, page.getByLabel('New Password', { exact: true }), `${TEST_PASSWORD}new`);
    await tabAndType(page, page.getByLabel('Confirm New Password'), `${TEST_PASSWORD}new`);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText(UNAVAILABLE);
    await expect(page.getByRole('listitem').filter({ hasText: UNAVAILABLE })).toHaveCount(0);
    await page.keyboard.type('x');
    await expect(page.getByRole('alert').filter({ hasText: UNAVAILABLE })).toBeVisible();
  });
});

test.describe('The deletion of the account', () => {
  test('brings no message of the browser on Enter in its empty password', async ({ page }) => {
    await openSignedIn(page, '/profile');
    await page.getByRole('button', { name: 'Delete Account' }).focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('alertdialog');
    const password = dialog.getByLabel('Current Password');
    await expect(password).toHaveAttribute('required');
    // The browser asks a field for its value with this event, and shows its bubble after it.
    await password.evaluate((input) => {
      input.addEventListener('invalid', () => input.setAttribute('data-asked', ''));
    });
    await password.focus();

    await page.keyboard.press('Enter');

    await expect(password).not.toHaveAttribute('data-asked');
    await expect(dialog).toBeVisible();
  });
});

test.describe('A new project', () => {
  const name = (page: Page) => page.getByRole('textbox', { name: 'Project Name' });
  const minimum = (page: Page) => page.getByRole('spinbutton', { name: 'Minimum' });
  const maximum = (page: Page) => page.getByRole('spinbutton', { name: 'Maximum' });

  async function openDialog(page: Page) {
    await page.getByRole('button', { name: 'New Project' }).focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog');
    await expectDialogOpened(dialog);
    return dialog;
  }

  test('shows the missing name, keeps a refusal above the buttons and forgets it on a close', async ({ page }) => {
    await openSignedIn(page, '/projects');
    await refuse(page, 'projects', 503);
    const dialog = await openDialog(page);
    await expect(dialog.getByText('Fields marked * are required.')).toBeVisible();
    // The dialog opens in the name, so Enter is pressed there and its error speaks.
    await expect(name(page)).toBeFocused();

    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText('Name is required');
    await expect(name(page)).toBeFocused();
    await expect(name(page)).toHaveAccessibleDescription('Name is required');
    await expect(dialog.getByText(stopped('field'))).toBeVisible();

    await page.keyboard.type('Flood prevention');
    await expect(dialog.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText(UNAVAILABLE);
    await expect(name(page)).toBeFocused();
    await expect(page.getByRole('listitem').filter({ hasText: UNAVAILABLE })).toHaveCount(0);

    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await openDialog(page);

    await expect(name(page)).toHaveValue('Flood prevention');
    await expect(page.getByText(UNAVAILABLE)).toHaveCount(0);
  });

  // Half a number leaves the value of the field empty, and the browser no longer says so itself.
  for (const half of ['-', '1e']) {
    test(`asks for a number where only "${half}" is typed`, async ({ page }) => {
      await openSignedIn(page, '/projects');
      await openDialog(page);
      await name(page).focus();
      await page.keyboard.type('Flood prevention');
      await minimum(page).focus();
      await emptyField(page);
      await page.keyboard.type(half);

      await page.keyboard.press('Enter');

      await expect(minimum(page)).toHaveAccessibleDescription('Enter a number');
      await expect(minimum(page)).toHaveAttribute('aria-invalid', 'true');
      await expect(minimum(page)).toBeFocused();
    });
  }

  // Stacked below 768 px, three columns from there.
  for (const width of [320, 390, 640, 768, 1280]) {
    test(`shows whole numbers and whole texts in a refused scale at ${width} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await openSignedIn(page, '/projects');
      const dialog = await openDialog(page);
      await name(page).focus();
      await page.keyboard.type('Flood prevention');
      await minimum(page).fill('1234.75');
      await maximum(page).fill('99.5');
      await dialog.getByLabel('Unit').fill('u'.repeat(51));
      await page.keyboard.press('Enter');
      await expect(maximum(page)).toHaveAccessibleDescription('Max must be greater than min');

      for (const [field, value] of [[minimum(page), '1234.75'], [maximum(page), '99.5']] as const) {
        const spare = await field.evaluate((input: HTMLInputElement, typed) => {
          const style = getComputedStyle(input);
          const pen = document.createElement('canvas').getContext('2d')!;
          pen.font = `${style.fontSize} ${style.fontFamily}`;
          // Borders, the padding that keeps clear of the icon and about 18 px for the arrows.
          const taken = [style.borderLeftWidth, style.borderRightWidth, style.paddingLeft, style.paddingRight]
            .map((size) => parseFloat(size))
            .reduce((sum, size) => sum + size, 18);
          return input.offsetWidth - taken - pen.measureText(typed).width;
        }, value);
        expect(spare, value).toBeGreaterThanOrEqual(0);
      }
      // No word of a message sticks out of its column.
      for (const message of await dialog.locator('p[id$="-error"] > span').all()) {
        expect(await message.evaluate((text) => text.parentElement!.scrollWidth - text.parentElement!.clientWidth)).toBe(0);
      }
      expect(await dialog.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    });
  }
});

test.describe('An invitation', () => {
  const email = (page: Page) => page.getByRole('textbox', { name: 'Email' });

  test('shows the missing address, keeps a refusal until the address changes, then goes out', async ({ page }) => {
    await openSignedIn(page, '/projects', { withProject: true });
    await refuse(page, 'projects/p1/invite', 409, 'already_member');
    await page.getByRole('button', { name: 'Project options' }).focus();
    await page.keyboard.press('Enter');
    await page.getByRole('menuitem', { name: 'Invite Expert' }).focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog');
    await expectDialogOpened(dialog);
    await dialog.getByRole('button', { name: 'Invite', exact: true }).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(email(page)).toBeFocused();
    expect(await heard()).toEqual(['Email is required']);
    await expect(dialog.getByText(stopped('field'))).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.keyboard.type('ada@example.com');
    await expect(dialog.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    const member = 'This account is already a member of the project.';
    await expect(page.getByRole('alert')).toHaveText(member);
    await expect(email(page)).toBeFocused();
    await page.keyboard.type('x');
    await expect(page.getByRole('alert')).toHaveCount(0);

    await answer(page, 'projects/p1/invite', 201);
    await page.keyboard.press('Enter');

    await expect(dialog.getByText('Invitation created')).toBeVisible();
  });
});
