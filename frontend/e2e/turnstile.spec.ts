import { test, expect, type Page } from '@playwright/test';
import { BUILT_APP_USER, mockSignIn, startBuiltApp, type BuiltApp } from './built-app';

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

/** The widget's frame as Cloudflare draws it: of another origin, inside a closed shadow root. */
const FRAMED_TURNSTILE = `
  window.turnstile = {
    render: (container) => {
      container.dataset.testid = 'bot-check';
      const frame = document.createElement('iframe');
      frame.style.cssText = 'display:block;width:300px;height:65px;border:0';
      frame.onload = () => { window.widgetFrameLoaded = true; };
      frame.src = 'https://bot-check.invalid/widget';
      const host = container.appendChild(document.createElement('div'));
      host.attachShadow({ mode: 'closed' }).append(frame);
      return 'widget-1';
    },
    reset: () => {},
    remove: () => {},
  };
`;

type FakeWidgetWindow = Window & {
  turnstileWidget: { callback: (token: string) => void; 'error-callback': () => void };
};

/**
 * Opens the sign-in form and fills it the way a password manager does, with the widget drawn
 * and no token handed over. Returns the token header of every sign-in request.
 */
async function openFilledForm(page: Page) {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  const tokens: (string | undefined)[] = [];
  await mockSignIn(page, (request) => tokens.push(request.headers()['x-turnstile-token']));
  await page.route('https://challenges.cloudflare.com/turnstile/v0/api.js*', (route) =>
    route.fulfill({ contentType: 'application/javascript', body: FAKE_TURNSTILE }),
  );

  await page.goto(`${app.origin}/login`);
  await page.getByPlaceholder('you@example.com').fill(BUILT_APP_USER.email);
  await page.getByPlaceholder('Enter your password').fill('TestPass123!@#');
  await page.waitForFunction(() => 'turnstileWidget' in window);
  return tokens;
}

const mint = (page: Page, token: string) =>
  page.evaluate((value) => (window as unknown as FakeWidgetWindow).turnstileWidget.callback(value), token);
const failWidget = (page: Page) =>
  page.evaluate(() => (window as unknown as FakeWidgetWindow).turnstileWidget['error-callback']());
const signInButton = (page: Page) => page.getByRole('button', { name: 'Sign In' });

/**
 * Opens the sign-in form under the framed widget, on a window too low to centre the card, with an
 * address that will not pass still in its field. Leaving the field then moves the button down by the
 * whole height of the error line, and a release near the button's old upper edge lands on the frame.
 * Scroll anchoring, switched off here, would keep the button under the pointer in Chromium and Firefox.
 */
async function openFramedForm(page: Page) {
  await page.setViewportSize({ width: 667, height: 375 });
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  await page.route('https://bot-check.invalid/**', (route) => route.fulfill({ contentType: 'text/html', body: '' }));
  await page.route('https://challenges.cloudflare.com/turnstile/v0/api.js*', (route) =>
    route.fulfill({ contentType: 'application/javascript', body: FRAMED_TURNSTILE }),
  );
  await page.goto(`${app.origin}/login`);
  await page.waitForFunction(() => 'widgetFrameLoaded' in window);
  await page.addStyleTag({ content: '* { overflow-anchor: none !important; }' });
  const email = page.getByPlaceholder('you@example.com');
  await email.fill('anna@');
  return email;
}

const unsent = (page: Page) => page.getByText("This form can't be sent yet. Check the 2 fields marked above.");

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

  test("judges the first press though the left field's error moves the button under the check's frame", async ({
    page,
  }) => {
    const email = await openFramedForm(page);

    await signInButton(page).hover({ position: { x: 40, y: 4 } });
    const pressed = (await signInButton(page).boundingBox())!;
    await page.mouse.down();
    await page.waitForTimeout(100);
    const held = (await page.getByTestId('bot-check').boundingBox())!;
    expect(held.y + held.height - pressed.y).toBeGreaterThan(4);
    await page.mouse.up();

    await expect(unsent(page)).toBeVisible();
    await expect(email).toBeFocused();
  });

  test.describe('by touch', () => {
    // Firefox's emulated tap keeps its click without any help, and of the three only WebKit's reaches the frame.
    test.use({ hasTouch: true });

    test("judges the first tap though the left field's error moves the button under the check's frame", async ({
      page,
    }) => {
      const email = await openFramedForm(page);

      // Not at measured coordinates: a frame after `fill`, Firefox scrolls the filled field back
      // into view. `tap` checks what lies under the point and tries again when the page has moved.
      await signInButton(page).tap({ position: { x: 40, y: 4 } });

      await expect(unsent(page)).toBeVisible();
      await expect(email).toBeFocused();
    });
  });

  test('says so and sends nothing when the check fails', async ({ page }) => {
    const tokens = await openFilledForm(page);

    await signInButton(page).click();
    await expect(page.getByRole('button', { name: 'Signing in...' })).toBeVisible();

    await failWidget(page);

    // Told once, by the widget's own line: an alert, and no toast beside it.
    await expect(page.getByRole('alert')).toHaveText(
      "We couldn't confirm you are human. Try again, and reload the page if it keeps failing.",
    );
    await expect(
      page.getByRole('listitem').filter({ hasText: "We couldn't confirm you are human" }),
    ).toHaveCount(0);
    await expect(signInButton(page)).toBeEnabled();
    expect(tokens).toEqual([]);
  });
});
