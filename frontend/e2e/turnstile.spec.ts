import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';

// One worker for the file, so that each browser builds the app once.
test.describe.configure({ mode: 'default' });

let app: BuiltApp;

// eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from this pattern
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(180_000);
  app = await startBuiltApp({ turnstileSiteKey: 'e2e-site-key' });
});

test.afterAll(async () => {
  await app?.close();
});

/** Cloudflare's script, cut down to what the app calls. The test itself mints the token. */
const FAKE_TURNSTILE = `
  window.turnstile = {
    render: (container, options) => {
      window.turnstileWidget = options;
      return 'widget-1';
    },
    reset: () => {},
    remove: () => {},
  };
`;

type FakeWidgetWindow = Window & {
  turnstileWidget: { callback: (token: string) => void; 'error-callback': () => void };
};

const USER = { id: 'u1', email: 'ada@example.com', first_name: 'Ada', last_name: null, photo_url: null };

/**
 * Opens the sign-in form and fills it the way a password manager does, with the widget drawn
 * and no token handed over. Returns the token header of every sign-in request.
 */
async function openFilledForm(page: Page) {
  let signedIn = false;
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.route('**/api/v1/auth/me', (route) =>
    signedIn ? route.fulfill({ json: USER }) : route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  const tokens: (string | undefined)[] = [];
  await page.route('**/api/v1/auth/login', (route) => {
    tokens.push(route.request().headers()['x-turnstile-token']);
    signedIn = true;
    return route.fulfill({ json: { access_token: 'token', token_type: 'bearer', user: USER } });
  });
  await page.route('**/api/v1/projects?*', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/invitations', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/assistant/config', (route) =>
    route.fulfill({ json: { enabled: false, mode: 'workflow' } }),
  );
  await page.route('https://challenges.cloudflare.com/turnstile/v0/api.js*', (route) =>
    route.fulfill({ contentType: 'application/javascript', body: FAKE_TURNSTILE }),
  );

  await page.goto(`${app.origin}/login`);
  await page.getByPlaceholder('you@example.com').fill(USER.email);
  await page.getByPlaceholder('Enter your password').fill('TestPass123!@#');
  await page.waitForFunction(() => 'turnstileWidget' in window);
  return tokens;
}

const mint = (page: Page, token: string) =>
  page.evaluate((value) => (window as unknown as FakeWidgetWindow).turnstileWidget.callback(value), token);
const failWidget = (page: Page) =>
  page.evaluate(() => (window as unknown as FakeWidgetWindow).turnstileWidget['error-callback']());
const signInButton = (page: Page) => page.getByRole('button', { name: 'Sign In' });

test.describe('The sign-in form with the bot check', () => {
  test('sends one request with the token once there is one', async ({ page }) => {
    const tokens = await openFilledForm(page);
    await signInButton(page).click();
    await expect(page.getByRole('button', { name: 'Signing in...' })).toBeVisible();
    await page.getByPlaceholder('Enter your password').press('Enter');
    expect(tokens).toEqual([]);

    await mint(page, 'e2e-token');

    await expect(page.getByRole('heading', { level: 1, name: 'Projects' })).toBeVisible();
    await expect(page).toHaveURL(`${app.origin}/projects`);
    expect(tokens).toEqual(['e2e-token']);
  });

  test('says so and sends nothing when the check fails', async ({ page }) => {
    const tokens = await openFilledForm(page);

    await signInButton(page).click();
    await expect(page.getByRole('button', { name: 'Signing in...' })).toBeVisible();

    await failWidget(page);

    // The toast repeats its text for screen readers, hence the first match.
    await expect(
      page.getByText("We couldn't confirm you are human. Try again, and reload the page if it keeps failing.").first(),
    ).toBeVisible();
    await expect(signInButton(page)).toBeEnabled();
    expect(tokens).toEqual([]);
  });
});
