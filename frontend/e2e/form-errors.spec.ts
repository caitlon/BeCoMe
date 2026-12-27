import { test, expect, type Page } from '@playwright/test';

import { listenToTheFocus, tabAndType } from './form-helpers';
import { TEST_PASSWORD } from './helpers';

/**
 * What the forms of an anonymous visitor say, and when, to a person at the keyboard. Nothing needs
 * the API: a route answers every request.
 */

const STRIP = /This form can't be sent yet/;
const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';
const OFFLINE = 'You seem to be offline. Check your connection and try again.';

async function openAnonymous(page: Page, path: string) {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.goto(path);
}

/** Answers one endpoint with a refusal. */
const refuse = (page: Page, endpoint: string, status: number, code?: string) =>
  page.route(`**/api/v1/${endpoint}`, (route) => route.fulfill({ status, json: { detail: 'Refused', code } }));

/** Answers one endpoint with success from here on, over whatever answered it before. */
const accept = (page: Page, endpoint: string, status: number) =>
  page.route(`**/api/v1/${endpoint}`, (route) => route.fulfill({ status, json: {} }));

/** The requests the page makes to one endpoint from here on. */
function sentTo(page: Page, endpoint: string) {
  const sent: string[] = [];
  page.on('request', (request) => {
    if (request.url().endsWith(`/api/v1/${endpoint}`)) sent.push(request.method());
  });
  return sent;
}

const email = (page: Page) => page.getByRole('textbox', { name: 'Email' });
const password = (page: Page) => page.getByLabel(/^(Password( \*)?|New password)$/);
const signIn = (page: Page) => page.getByRole('button', { name: 'Sign In' });

async function sendSignIn(page: Page) {
  await email(page).focus();
  await page.keyboard.type('ada@example.com');
  await page.keyboard.press('Tab');
  await page.keyboard.type(TEST_PASSWORD);
  await page.keyboard.press('Enter');
}

test.describe('The sign-in form', () => {
  test('starts at the first wrong field, and says nothing else of a submit it stops', async ({ page }) => {
    await openAnonymous(page, '/login');
    await signIn(page).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(email(page)).toBeFocused();
    expect(await heard()).toEqual(['Email is required']);
    await expect(page.getByText("This form can't be sent yet. Check the 2 fields marked above.")).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.keyboard.type('ada@example.com');
    await expect(page.getByText("This form can't be sent yet. Check the field marked above.")).toBeVisible();
    await page.keyboard.press('Tab');
    await page.keyboard.type(TEST_PASSWORD);

    await expect(page.getByText(STRIP)).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
  });

  test('speaks through the error when the wrong field has the focus, each time', async ({ page }) => {
    await openAnonymous(page, '/login');
    await email(page).focus();

    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText('Email is required');
    await expect(email(page)).toBeFocused();
    const first = await page.getByRole('alert').elementHandle();

    await page.keyboard.press('Enter');

    // The same words in a new element, which is what makes a screen reader say them again.
    await expect.poll(() => first!.evaluate((element) => element.isConnected)).toBe(false);
    await expect(page.getByRole('alert')).toHaveText('Email is required');
  });

  test('judges the first press of the button, which the error of the left field would move', async ({ page }) => {
    await openAnonymous(page, '/login');
    await email(page).fill('anna@');

    // A press takes a moment, in which the error line under the left field moves the button down (in the
    // centred card by half the line's height), away from a pointer near its upper edge.
    await signIn(page).click({ position: { x: 40, y: 4 }, delay: 100 });

    await expect(page.getByText("This form can't be sent yet. Check the 2 fields marked above.")).toBeVisible();
    await expect(email(page)).toBeFocused();
  });

  test('keeps a refused sign-in on the page until the person changes what was typed', async ({ page }) => {
    await page.clock.install();
    await openAnonymous(page, '/login');
    await refuse(page, 'auth/login', 401, 'invalid_credentials');

    await sendSignIn(page);

    const alert = page.getByRole('alert');
    await expect(alert).toHaveText('Incorrect email or password.');
    await expect(page.getByRole('listitem').filter({ hasText: 'Incorrect email or password.' })).toHaveCount(0);
    await expect(password(page)).toBeFocused();
    // Longer than any toast stays.
    await page.clock.fastForward(60_000);
    await expect(alert).toBeVisible();

    await page.keyboard.type('x');

    await expect(alert).toHaveCount(0);
  });

  test('keeps the answer of a service that is down while the person types', async ({ page }) => {
    await openAnonymous(page, '/login');
    await refuse(page, 'auth/login', 503);

    await sendSignIn(page);
    const alert = page.getByRole('alert');
    await expect(alert).toHaveText(UNAVAILABLE);

    await page.keyboard.type('x');

    await expect(alert).toBeVisible();
  });
});

test.describe('The confirmation of an address', () => {
  const confirm = (page: Page) => page.getByRole('button', { name: 'Confirm email' });

  test('asks for the password at its field, and tells a wrong one there once', async ({ page }) => {
    await openAnonymous(page, '/verify-email?token=e2e-token');
    await refuse(page, 'auth/verify-email', 403);
    await confirm(page).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(password(page)).toBeFocused();
    expect(await heard()).toEqual(['Password is required']);
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.keyboard.type(TEST_PASSWORD);
    await page.keyboard.press('Enter');

    const wrong = "That password doesn't match this link. Check it and try again.";
    await expect(page.getByRole('alert')).toHaveText(wrong);
    await expect(page.getByRole('alert')).toHaveCount(1);
    await expect(password(page)).toHaveAccessibleDescription(wrong);
    await expect(password(page)).toHaveAttribute('aria-invalid', 'true');

    await page.keyboard.type('x');

    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(password(page)).toHaveAttribute('aria-invalid', 'false');
  });

  test('keeps a lockout above the button while the person types', async ({ page }) => {
    await openAnonymous(page, '/verify-email?token=e2e-token');
    await refuse(page, 'auth/verify-email', 429);

    await password(page).focus();
    await page.keyboard.type(TEST_PASSWORD);
    await page.keyboard.press('Enter');

    const locked = 'Too many attempts. Your link still works, so try it again in a few minutes.';
    await expect(page.getByRole('alert')).toHaveText(locked);

    await page.keyboard.type('x');

    await expect(page.getByRole('alert')).toHaveText(locked);
    await expect(password(page)).toHaveAttribute('aria-invalid', 'false');

    // The next submit takes it down, here one that the form's own rules stop.
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.press('Backspace');
    await page.keyboard.press('Enter');

    await expect(page.getByText(locked)).toHaveCount(0);
  });

  test('says above the button that the service is down', async ({ page }) => {
    await openAnonymous(page, '/verify-email?token=e2e-token');
    await refuse(page, 'auth/verify-email', 503);

    await password(page).focus();
    await page.keyboard.type(TEST_PASSWORD);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText(UNAVAILABLE);
    await expect(password(page)).toBeFocused();
    await expect(page.getByRole('listitem').filter({ hasText: 'temporarily unavailable' })).toHaveCount(0);
  });
});

test.describe('The registration', () => {
  const create = (page: Page) => page.getByRole('button', { name: 'Create Account' });

  test('names every missing field at once, and keeps a refusal until it is repaired', async ({ page }) => {
    await openAnonymous(page, '/register');
    await refuse(page, 'auth/register', 422);
    await expect(page.getByText('Fields marked * are required.')).toBeVisible();
    await create(page).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(email(page)).toBeFocused();
    expect(await heard()).toEqual(['Email is required']);
    await expect(page.getByText("This form can't be sent yet. Check the 5 fields marked above.")).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    // The requirements of an address are read with its field while they are on the page.
    await page.keyboard.type('ada@');
    await expect(email(page)).toHaveAccessibleDescription(/^Invalid email address .*A domain \(e\.g\., gmail\.com\) not met/);
    await page.keyboard.type('example.com');
    await expect(email(page)).toHaveAccessibleDescription('');
    await tabAndType(page, password(page), TEST_PASSWORD);
    await tabAndType(page, page.getByLabel('Confirm Password'), TEST_PASSWORD);
    await tabAndType(page, page.getByLabel('First Name'), 'Ada');
    await tabAndType(page, page.getByLabel('Last Name'), 'Lovelace');
    await expect(page.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    const failed = page.getByRole('alert');
    await expect(failed).toHaveText('Failed to create account');
    await page.keyboard.type('x');
    await expect(failed).toHaveCount(0);

    await accept(page, 'auth/register', 202);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('heading', { name: 'Check your inbox', level: 1 })).toBeFocused();
  });
});

test.describe('A forgotten password', () => {
  const send = (page: Page) => page.getByRole('button', { name: 'Send reset link' });

  test('asks for the address, and keeps a limit above the button until the next send', async ({ page }) => {
    await openAnonymous(page, '/forgot-password');
    await refuse(page, 'auth/forgot-password', 429);
    await send(page).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(email(page)).toBeFocused();
    expect(await heard()).toEqual(['Email is required']);
    await expect(page.getByText("This form can't be sent yet. Check the field marked above.")).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.keyboard.type('ada@example.com');
    await expect(page.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    const limited = 'Too many attempts. Please wait a moment and try again.';
    await expect(page.getByRole('alert')).toHaveText(limited);
    await page.keyboard.type('x');
    await expect(page.getByRole('alert')).toHaveText(limited);

    await accept(page, 'auth/forgot-password', 202);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('heading', { name: 'Check your inbox', level: 1 })).toBeFocused();
  });

  test('says without a network that nothing went out, and sends it once there is one', async ({ page }) => {
    await openAnonymous(page, '/forgot-password');
    await accept(page, 'auth/forgot-password', 202);
    const sent = sentTo(page, 'auth/forgot-password');
    await email(page).focus();
    await page.keyboard.type('ada@example.com');
    await page.context().setOffline(true);

    await page.keyboard.press('Enter');

    await expect(page.getByRole('alert')).toHaveText(OFFLINE);
    await expect(email(page)).toBeFocused();
    expect(sent).toEqual([]);

    await page.context().setOffline(false);
    await page.keyboard.press('Enter');

    await expect(page.getByRole('heading', { name: 'Check your inbox', level: 1 })).toBeFocused();
    expect(sent).toHaveLength(1);
  });

  test('says at the field of a Czech page, in Czech, that the address is not whole', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('become-language', 'cs'));
    await openAnonymous(page, '/forgot-password');
    const sent = sentTo(page, 'auth/forgot-password');
    const address = page.getByRole('textbox', { name: 'E-mail' });
    await address.focus();
    await page.keyboard.type('anna@');

    await page.keyboard.press('Enter');

    await expect(address).toHaveAccessibleDescription('Neplatná e-mailová adresa');
    await expect(address).toHaveAttribute('aria-invalid', 'true');
    expect(sent).toEqual([]);
  });
});

test.describe('A new password', () => {
  const reset = (page: Page) => page.getByRole('button', { name: 'Reset password' });

  test('names both fields, and keeps the answer to a bad link while the person types', async ({ page }) => {
    await openAnonymous(page, '/reset-password?token=e2e-token');
    await refuse(page, 'auth/reset-password', 400);
    await reset(page).focus();
    const heard = await listenToTheFocus(page);

    await page.keyboard.press('Enter');

    await expect(password(page)).toBeFocused();
    expect(await heard()).toEqual(['At least 12 characters']);
    await expect(page.getByText("This form can't be sent yet. Check the 2 fields marked above.")).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);

    await page.keyboard.type(`${TEST_PASSWORD}x`);
    await tabAndType(page, page.getByLabel('Confirm new password'), TEST_PASSWORD);
    await page.keyboard.press('Enter');
    await expect(page.getByText('Passwords must match')).toBeVisible();
    await password(page).focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type(TEST_PASSWORD);
    await expect(page.getByText(STRIP)).toHaveCount(0);
    await page.keyboard.press('Enter');

    const badLink = page.getByRole('alert').filter({ hasText: 'This reset link is invalid or has expired.' });
    await expect(badLink).toBeVisible();
    const newLink = badLink.getByRole('link', { name: 'Request a new link' });
    await expect(newLink).toHaveAttribute('href', '/forgot-password');
    // The confirmation no longer matches, and its own error appears beside the strip.
    await page.keyboard.type('x');
    await expect(badLink).toBeVisible();
    await page.keyboard.press('Backspace');

    await accept(page, 'auth/reset-password', 200);
    await page.keyboard.press('Enter');

    await expect(page).toHaveURL('/login');
  });

  test('leads from the answer to a bad link to a new one', async ({ page }) => {
    await openAnonymous(page, '/reset-password?token=e2e-token');
    await refuse(page, 'auth/reset-password', 400);
    await password(page).focus();
    await page.keyboard.type(TEST_PASSWORD);
    await tabAndType(page, page.getByLabel('Confirm new password'), TEST_PASSWORD);
    await page.keyboard.press('Enter');

    await page.getByRole('alert').getByRole('link', { name: 'Request a new link' }).focus();
    await page.keyboard.press('Enter');

    await expect(page.getByRole('heading', { name: 'Reset your password', level: 1 })).toBeVisible();
  });
});
