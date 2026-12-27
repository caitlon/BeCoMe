import { test, expect, type Page, type Request, type Route } from '@playwright/test';
import { mockApp, openPanel, QUESTION, sse, STREAM, USER } from './assistant-app';
import { faded, headingOrderViolations, settle, violationsOf } from './axe';
import { expectDialogOpened } from './helpers';
import { tabKey } from './tab-key';

// The panel exists only in a build made with VITE_ASSISTANT_ENABLED=true. In CI only the
// `chromium-assistant` shard of the E2E job sets it, so the file runs there and skips in
// every other shard. To run it locally, start the suite with the flag in the environment
// so the dev server Playwright launches picks it up:
//   VITE_ASSISTANT_ENABLED=true npx playwright test e2e/assistant-panel.spec.ts --project=chromium
// Nothing here needs the API: every request the app makes is answered by a route.
test.skip(
  process.env.VITE_ASSISTANT_ENABLED !== 'true',
  'The assistant is built only with VITE_ASSISTANT_ENABLED=true'
);

const SOURCE = {
  n: 1,
  title: 'Reading the result',
  section: 'Best compromise',
  snippet: 'The best compromise is the midpoint of the mean and the median.',
  url: 'https://docs.becomify.app/user/reading-the-result#best-compromise',
  layer: 'public',
};

const ANSWER = {
  answer: 'The best compromise is the midpoint of the mean and the median [1].',
  sources: [SOURCE],
  tools_used: ['search_docs'],
  checks: { citations_valid: true, numbers_grounded: true, ungrounded_numbers: [] },
  usage: { input_tokens: 10, output_tokens: 12, total_tokens: 22, llm_calls: 1, complete: true },
  timing: { ttft_ms: 40, total_ms: 400 },
};

const PROJECT_ID = '6f1c2f0e-8f3b-4c55-9d6e-0a1b2c3d4e5f';
const PROJECT = {
  id: PROJECT_ID,
  name: 'Flood prevention',
  description: null,
  scale_min: 0,
  scale_max: 5,
  scale_unit: 'points',
  admin_id: USER.id,
  created_at: '2026-01-01T00:00:00Z',
  member_count: 1,
  is_example: false,
  role: 'admin',
};

const streamed = (route: Route) =>
  route.fulfill({
    status: 200,
    contentType: 'text/event-stream',
    body: sse([
      ['token', { text: 'The best compromise ' }],
      ['token', { text: 'is the midpoint of the mean and the median [1].' }],
      ['done', ANSWER],
    ]),
  });

const refused = (status: number, headers: Record<string, string> = {}) => (route: Route) =>
  route.fulfill({ status, headers, contentType: 'application/json', body: JSON.stringify({ detail: 'internal detail' }) });

const questionOf = (request: Request): string => (request.postDataJSON() as { message: string }).message;

/** What the project page needs to stay on screen: any failed load sends the user back to the list. */
async function mockProject(page: Page) {
  await page.route(`**/api/v1/projects/${PROJECT_ID}`, (route) => route.fulfill({ json: PROJECT }));
  for (const part of ['opinions', 'members', 'invitations']) {
    await page.route(`**/api/v1/projects/${PROJECT_ID}/${part}`, (route) => route.fulfill({ json: [] }));
  }
}

const box = (page: Page) => page.getByRole('textbox', { name: 'Your question' });

async function ask(page: Page) {
  await box(page).fill(QUESTION);
  await box(page).press('Enter');
}

/** The WCAG violations inside the open panel. */
const auditDialog = (page: Page) => violationsOf(page, '[role="dialog"]');

test.describe('Assistant panel', () => {
  test('streams an answer and shows its source', async ({ page }) => {
    await mockApp(page, streamed);
    await openPanel(page);

    const requestSent = page.waitForRequest(STREAM);
    await ask(page);

    const body = (await requestSent).postDataJSON();
    expect(body).toMatchObject({ message: QUESTION, project_id: null, locale: 'en', history: [] });
    const feed = page.getByRole('log', { name: 'Conversation' });
    await expect(feed).toContainText(QUESTION);
    await expect(feed).toContainText('The best compromise is the midpoint of the mean and the median');
    await expect(feed.getByRole('button', { name: /Reading the result/ })).toBeVisible();
    await expect(box(page)).toHaveValue('');
    await expect(feed).toMatchAriaSnapshot(`
      - log "Conversation":
        - text: "/^You: ${QUESTION.replace('?', '\\\\?')} Assistant:$/"
        - paragraph: /The best compromise is the midpoint/
    `);
    await expect(page.getByRole('dialog').getByRole('status')).toHaveText('Answer ready');

    await feed.getByRole('button', { name: /Reading the result/ }).click();
    await expect(feed.getByText(SOURCE.snippet)).toBeVisible();

    expect(await auditDialog(page)).toEqual([]);
  });

  test('Stop ends a running answer, and Escape does not', async ({ page }) => {
    // Never answered: the request hangs until the page aborts it.
    await mockApp(page, () => new Promise(() => undefined));
    await openPanel(page);
    const aborted = page.waitForEvent('requestfailed', (request) => request.url().includes('/assistant/chat/stream'));

    await ask(page);
    const stop = page.getByRole('button', { name: 'Stop' });
    await expect(stop).toBeVisible();
    await expect(page.getByRole('log').getByText('Answering…')).toBeVisible();
    await expect(page.getByRole('dialog').getByRole('status')).toHaveText('Answering');
    await expect(box(page)).toBeEnabled();

    const dialog = page.getByRole('dialog', { name: 'Assistant' });
    await page.keyboard.press('Escape');
    // A closing sheet stays in the DOM through its exit animation, so "visible" alone would
    // pass a sheet that has begun to close: read its state, which flips the moment it does.
    await expect(dialog).toHaveAttribute('data-state', 'open');
    await expect(stop).toBeVisible();

    await stop.click();
    expect((await aborted).failure()?.errorText).toMatch(/abort|cancel/i);
    await expect(page.getByRole('log').getByText('Stopped')).toBeVisible();
    await expect(dialog.getByRole('status')).toHaveText('Stopped');
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible();

    // With nothing running the same key closes the panel, so it is one the panel acts on.
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
  });

  for (const viewport of [{ width: 1280, height: 800 }, { width: 390, height: 844 }]) {
    test(`the focus stays on the button after Send and after the answer, at ${viewport.width} px`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      let answer: () => void = () => undefined;
      const held = new Promise<void>((resolve) => (answer = resolve));
      await mockApp(page, async (route) => {
        await held;
        await streamed(route);
      });
      await page.goto('/about');
      if (viewport.width < 1280) await page.getByRole('button', { name: 'Open menu' }).click();
      await page.getByRole('button', { name: 'Assistant' }).first().click();
      const dialog = page.getByRole('dialog', { name: 'Assistant' });
      const send = dialog.getByRole('button', { name: 'Send' });

      await box(page).fill(QUESTION);
      await box(page).press(tabKey(testInfo));
      await expect(send).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(dialog.getByRole('button', { name: 'Stop' })).toBeFocused();
      answer();

      await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');
      await expect(send).toHaveAttribute('aria-disabled', 'true');
      await expect(send).toBeFocused();
    });
  }

  for (const theme of ['light', 'dark'] as const) {
    test(`a pasted question over the limit is kept whole, explained and sent once it is shortened, ${theme} theme`, async ({ page }) => {
      const long = `${'abcd '.repeat(900).slice(0, 4499)}?`;
      const tooLong = 'This question is too long. Shorten it to 4000 characters or fewer to send it.';
      const sent: string[] = [];
      page.on('request', (request) => {
        if (request.url().includes('/assistant/chat/stream')) sent.push(questionOf(request));
      });
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
      await mockApp(page, streamed);
      await openPanel(page);
      await expect(page.locator('html')).toHaveClass(new RegExp(theme));
      const dialog = page.getByRole('dialog', { name: 'Assistant' });
      const send = dialog.getByRole('button', { name: 'Send' });
      const alert = dialog.getByRole('alert');

      // The whole text at once, as a paste arrives, without touching the system clipboard.
      await box(page).focus();
      await page.keyboard.insertText(long);

      await expect(box(page)).toHaveValue(long);
      await expect(alert).toHaveText(tooLong);
      await expect(box(page)).toHaveAttribute('aria-invalid', 'true');
      await expect(box(page)).toHaveAccessibleDescription(tooLong);
      await expect(dialog.getByText('4500 / 4000')).toBeVisible();
      // The sheet slides in: the audit and the forced click below need it in place.
      await expect(send).toBeInViewport({ ratio: 1 });
      expect(await auditDialog(page)).toEqual([]);

      const first = await alert.elementHandle();
      await box(page).press('Enter');
      await expect.poll(() => first?.evaluate((node) => node.isConnected)).toBe(false);
      const second = await alert.elementHandle();
      // Playwright takes aria-disabled for disabled, so the click is forced. It still lands where a
      // person's would.
      await send.click({ force: true });
      await expect.poll(() => second?.evaluate((node) => node.isConnected)).toBe(false);
      await expect(box(page)).toHaveValue(long);

      const shortened = long.slice(-4000);
      await box(page).fill(shortened);
      await expect(alert).toHaveCount(0);
      await box(page).press('Enter');

      await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');
      expect(sent).toEqual([shortened.trim()]);
    });
  }

  test('a rate limit names the wait and puts the question back in the box', async ({ page }) => {
    await mockApp(page, refused(429, { 'Retry-After': '2520' }));
    await openPanel(page);

    await ask(page);

    await expect(page.getByText('Message limit reached. Try again in 42 min.')).toBeVisible();
    await expect(box(page)).toHaveValue(QUESTION);
    await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
    await expect(page.getByText('internal detail')).toHaveCount(0);
  });

  test('a rate limit with no Retry-After, as the API sends it, offers Try again at once', async ({ page }) => {
    let calls = 0;
    await mockApp(page, (route) => (++calls === 1 ? refused(429)(route) : streamed(route)));
    await openPanel(page);

    await ask(page);

    await expect(page.getByText('Message limit reached. Try again later.')).toBeVisible();
    await expect(box(page)).toHaveValue(QUESTION);
    const retried = page.waitForRequest(STREAM);
    await page.getByRole('button', { name: 'Try again' }).click();

    expect(questionOf(await retried)).toBe(QUESTION);
    await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');
  });

  test('an unavailable model keeps the question and Try again re-sends it', async ({ page }) => {
    let calls = 0;
    await mockApp(page, (route) => (++calls === 1 ? refused(503)(route) : streamed(route)));
    await openPanel(page);

    await ask(page);
    await expect(page.getByText('The assistant is temporarily unavailable.')).toBeVisible();
    await expect(box(page)).toHaveValue(QUESTION);

    const retried = page.waitForRequest(STREAM);
    await page.getByRole('button', { name: 'Try again' }).click();

    expect(questionOf(await retried)).toBe(QUESTION);
    await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');
    await expect(box(page)).toHaveValue('');
    await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0);
  });

  test('a project that is gone offers to ask without it', async ({ page }) => {
    await mockApp(page, (route) => (route.request().postDataJSON().project_id ? refused(404)(route) : streamed(route)));
    await mockProject(page);
    await openPanel(page, `/projects/${PROJECT_ID}`);
    await expect(page.getByRole('dialog', { name: 'Assistant' })).toHaveAccessibleDescription('Project “Flood prevention”');

    await ask(page);
    await expect(page.getByText('This project is not available.')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Open projects' })).toHaveAttribute('href', '/projects');
    await expect(box(page)).toHaveValue(QUESTION);

    await page.getByRole('button', { name: 'Ask without the project' }).click();
    await expect(page.getByRole('dialog', { name: 'Assistant' })).toHaveAccessibleDescription('Method and app');

    const general = page.waitForRequest(STREAM);
    await box(page).press('Enter');

    expect((await general).postDataJSON()).toMatchObject({ message: QUESTION, project_id: null });
    await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');
  });

  test('a question typed in a project waits there and does not go to the general window', async ({ page }) => {
    await mockApp(page, streamed);
    await mockProject(page);
    await openPanel(page, `/projects/${PROJECT_ID}`);
    const dialog = page.getByRole('dialog', { name: 'Assistant' });
    await expect(dialog).toHaveAccessibleDescription('Project “Flood prevention”');
    await box(page).fill('typed in the project');
    await dialog.getByRole('button', { name: 'Close' }).click();

    await page.getByRole('navigation').getByRole('link', { name: 'Docs' }).click();
    // The header is there on every page, and its button opens the panel for the page on the screen.
    await expect(page.getByRole('heading', { level: 1, name: 'Documentation' })).toBeVisible();
    await page.getByRole('button', { name: 'Assistant' }).first().click();
    await expect(dialog).toHaveAccessibleDescription('Method and app');
    await expect(box(page)).toHaveValue('');
    await expect(dialog.getByRole('button', { name: 'Send' })).toBeDisabled();
    await box(page).fill('typed in the general window');
    await dialog.getByRole('button', { name: 'Close' }).click();

    await page.goBack();
    await expect(page.getByRole('heading', { level: 1, name: 'Flood prevention' })).toBeVisible();
    await page.getByRole('button', { name: 'Assistant' }).first().click();
    await expect(dialog).toHaveAccessibleDescription('Project “Flood prevention”');
    await expect(box(page)).toHaveValue('typed in the project');
  });

  test('a stream that breaks keeps the text it delivered and offers to ask again', async ({ page }) => {
    let calls = 0;
    await mockApp(page, (route) =>
      ++calls === 1
        ? route.fulfill({
            status: 200,
            contentType: 'text/event-stream',
            body: sse([['token', { text: 'The best compromise is' }]]),
          })
        : streamed(route)
    );
    await openPanel(page);

    await ask(page);
    await expect(page.getByText('The connection dropped before the answer finished.')).toBeVisible();
    await expect(page.getByRole('log')).toContainText('The best compromise is');

    const retried = page.waitForRequest(STREAM);
    await page.getByRole('button', { name: 'Try again' }).click();

    expect(questionOf(await retried)).toBe(QUESTION);
    await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');
  });

  for (const theme of ['light', 'dark'] as const) {
    test(`the clear confirmation passes the WCAG audit in the ${theme} theme`, async ({ page }) => {
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
      await mockApp(page, streamed);
      await openPanel(page);
      await ask(page);
      await expect(page.getByRole('log')).toContainText('is the midpoint');
      await page.getByRole('button', { name: 'Clear conversation' }).click();
      await expect(page.getByRole('group', { name: 'Clear the conversation? This cannot be undone.' })).toBeVisible();
      await expect(page.locator('html')).toHaveClass(new RegExp(theme));

      expect(await auditDialog(page)).toEqual([]);
    });
  }

  test('on a phone the panel is a bottom sheet that can be closed', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await mockApp(page, streamed);
    await page.goto('/about');
    await page.getByRole('button', { name: 'Open menu' }).click();
    await page.getByRole('button', { name: 'Assistant' }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Assistant' });
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute('data-state', 'open');

    await expect(async () => {
      const sheet = await dialog.boundingBox();
      expect(sheet?.x).toBe(0);
      expect(sheet?.width).toBe(390);
      expect((sheet?.y ?? 0) + (sheet?.height ?? 0)).toBe(844);
      expect(sheet?.height).toBeLessThan(844);
    }).toPass();

    await ask(page);
    await expect(page.getByRole('log')).toContainText('is the midpoint of the mean and the median');

    await dialog.getByRole('button', { name: 'Close' }).click();
    await expect(dialog).toBeHidden();
  });

  test('speaks Czech when the interface is Czech', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('become-language', 'cs'));
    await mockApp(page, streamed);
    await page.goto('/about');
    await page.getByRole('button', { name: 'Asistent' }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Asistent' });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('Zeptejte se na metodu nebo aplikaci')).toBeVisible();

    const requestSent = page.waitForRequest(STREAM);
    const field = dialog.getByRole('textbox', { name: 'Vaše otázka' });
    await field.fill(QUESTION);
    await field.press('Enter');

    expect((await requestSent).postDataJSON()).toMatchObject({ locale: 'cs' });
    await expect(dialog.getByRole('log', { name: 'Konverzace' })).toContainText('is the midpoint of the mean and the median');
    await expect(dialog.getByRole('button', { name: /Reading the result/ })).toBeVisible();
    await expect(dialog.getByRole('log')).toMatchAriaSnapshot(`
      - log:
        - text: "/^Vy: ${QUESTION.replace('?', '\\\\?')} Asistent:$/"
    `);
    await expect(dialog.getByRole('status')).toHaveText('Odpověď je hotová');
  });

  for (const { theme, width } of [
    { theme: 'dark', width: 1280 },
    { theme: 'light', width: 390 },
    { theme: 'dark', width: 390 },
  ]) {
    test(`an answer and its open source pass the WCAG audit, ${theme} theme, ${width} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
      await mockApp(page, streamed);
      await page.goto('/about');
      await expect(page.locator('html')).toHaveClass(theme);
      if (width < 1280) await page.getByRole('button', { name: 'Open menu' }).click();
      await page.getByRole('button', { name: 'Assistant' }).first().click();
      const dialog = page.getByRole('dialog', { name: 'Assistant' });
      await expectDialogOpened(dialog);

      await ask(page);

      const feed = page.getByRole('log', { name: 'Conversation' });
      await expect(feed).toContainText('is the midpoint of the mean and the median');
      await feed.getByRole('button', { name: /Reading the result/ }).click();
      await expect(feed.getByText(SOURCE.snippet)).toBeVisible();
      await expect(dialog.getByRole('status')).toHaveText('Answer ready');
      expect(await auditDialog(page)).toEqual([]);
    });
  }

  for (const theme of ['light', 'dark'] as const) {
    test(`the privacy card and the tour step of the assistant pass the WCAG audit, ${theme} theme`, async ({ page }) => {
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
      await mockApp(page, streamed);
      await page.goto('/profile');
      await expect(page.locator('html')).toHaveClass(theme);
      await expect(page.getByRole('heading', { level: 2, name: 'Assistant Privacy' })).toBeVisible();
      await settle(page);
      expect.soft(await violationsOf(page), 'the profile').toEqual([]);
      expect.soft(await headingOrderViolations(page), 'headings of the profile').toEqual([]);

      await page.goto('/onboarding');
      // The assistant's step joins once its part has loaded. Until then there are six steps and the sixth is the last.
      await expect(page.getByText('Step 1 of 7', { exact: true })).toBeVisible();
      await page.getByRole('button', { name: 'Go to step 6' }).click();
      await expect(page.getByRole('heading', { level: 2, name: 'Ask the assistant' })).toBeVisible();
      await faded(page);
      expect.soft(await violationsOf(page), 'the step of the tour').toEqual([]);
      expect.soft(await headingOrderViolations(page), 'headings of the step').toEqual([]);
    });
  }

  test('clearing asks first and then empties the conversation', async ({ page }) => {
    await mockApp(page, streamed);
    await openPanel(page);
    await ask(page);
    await expect(page.getByRole('log')).toContainText('is the midpoint');

    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await expect(page.getByRole('group', { name: 'Clear the conversation? This cannot be undone.' })).toBeVisible();
    await page.getByRole('button', { name: 'Keep' }).click();
    await expect(page.getByRole('log')).toContainText('is the midpoint');

    await page.getByRole('button', { name: 'Clear conversation' }).click();
    await page.getByRole('button', { name: 'Clear', exact: true }).click();

    await expect(page.getByRole('log')).toHaveCount(0);
    await expect(page.getByText('Ask about the method or the app')).toBeVisible();
  });
});
