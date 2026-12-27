import { test, expect, type Locator, type Page, type Route, type TestInfo } from '@playwright/test';
import { mockApp, openPanel, QUESTION, sse, USER } from './assistant-app';
import { mockProject } from './project-app';
import { tabKey } from './tab-key';

// Same gate as assistant-panel.spec.ts: the panel is built only with VITE_ASSISTANT_ENABLED=true.
test.skip(
  process.env.VITE_ASSISTANT_ENABLED !== 'true',
  'The assistant is built only with VITE_ASSISTANT_ENABLED=true'
);

const source = (n: number, layer: string) => ({ n, title: `Reading the result ${n}`, section: '', snippet: 'A quote.', url: 'https://docs.becomify.app/user', layer });

const DONE = {
  answer: 'The midpoint of the mean and the median [1] [2].',
  sources: [source(1, 'public'), source(2, 'local')],
  tools_used: [],
  checks: { citations_valid: true, numbers_grounded: true, ungrounded_numbers: [] },
  usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, llm_calls: 1, complete: true },
  timing: { ttft_ms: 1, total_ms: 2 },
};

const answered = (route: Route) => route.fulfill({ contentType: 'text/event-stream', body: sse([['done', DONE]]) });

const panel = (page: Page) => page.getByRole('dialog', { name: 'Assistant' });
const box = (page: Page) => page.getByRole('textbox', { name: 'Your question' });
const close = (page: Page) => panel(page).getByRole('button', { name: 'Close' });
const main = (page: Page) => page.locator('#main-content');

/** With reduced motion a CSS change takes one more frame, so a box is read two frames after a key. */
const frames = (page: Page) => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

/** From the question box: Send stands after it, also while there is nothing to send. */
async function tabPastTheEnd(page: Page, testInfo: TestInfo) {
  await page.keyboard.press(tabKey(testInfo));
  await expect(panel(page).getByRole('button', { name: 'Send' })).toBeFocused();
  await page.keyboard.press(tabKey(testInfo));
}

async function ask(page: Page) {
  await box(page).fill(QUESTION);
  await box(page).press('Enter');
  await expect(page.getByRole('log')).toContainText('The midpoint');
}

test.describe('Beside the page, on a desktop', () => {
  test.beforeEach(async ({ page }) => {
    await mockApp(page, answered);
  });

  test('Tab past the last control goes on through the page, and Escape there closes the panel', async ({ page }, testInfo) => {
    await openPanel(page, '/faq');
    await expect(box(page)).toBeFocused();

    await tabPastTheEnd(page, testInfo);
    await expect(main(page)).toBeFocused();
    const question = main(page).locator('button[aria-expanded]:focus');
    for (let press = 0; press < 10 && (await question.count()) === 0; press++) await page.keyboard.press(tabKey(testInfo));
    await page.keyboard.press('Enter');
    await expect(question).toHaveAttribute('aria-expanded', 'true');
    await expect(panel(page)).toHaveAttribute('data-state', 'open');

    await page.keyboard.press('Escape');
    await expect(panel(page)).toBeHidden();
    await expect(question).toHaveCount(1);
  });

  // Safari passes over the buttons with a plain Tab, unless its user has set it otherwise.
  test('a plain Tab from the question box leads to the page as well', async ({ page }) => {
    await openPanel(page, '/faq');
    await expect(box(page)).toBeFocused();

    await page.keyboard.press('Tab');
    if (await panel(page).locator(':focus').count()) await page.keyboard.press('Tab');

    await expect(main(page)).toBeFocused();
  });

  test('both ends of the panel lead to the page, and the end of the page leads back', async ({ page }, testInfo) => {
    const tab = tabKey(testInfo);
    await openPanel(page, '/faq');
    await close(page).focus();
    await page.keyboard.press(`Shift+${tab}`);
    await expect(main(page)).toBeFocused();

    await page.getByRole('contentinfo').getByRole('link').last().focus();
    await page.keyboard.press(tab);
    await expect(close(page)).toBeFocused();

    await box(page).fill('typed');
    await box(page).focus();
    await tabPastTheEnd(page, testInfo);
    await expect(main(page)).toBeFocused();
  });

  test('the focus goes back to the button on the page that opened the panel', async ({ page }, testInfo) => {
    await mockProject(page, {}, answered);
    await page.goto('/projects/p1');
    const explain = page.getByRole('button', { name: 'Explain this result' });
    await explain.focus();
    await page.keyboard.press('Enter');
    await expect(box(page)).toBeFocused();

    await tabPastTheEnd(page, testInfo);

    await expect(explain).toBeFocused();
    await expect(panel(page)).toHaveAttribute('data-state', 'open');
  });

  test('Escape uncovers the control under the panel and leaves it the focus', async ({ page }, testInfo) => {
    await mockProject(page, {}, answered);
    await page.setViewportSize({ width: 1280, height: 720 });
    await page.goto('/projects/p1');
    const explain = page.getByRole('button', { name: 'Explain this result' });
    await explain.press('Enter');
    await expect(box(page)).toBeFocused();
    await tabPastTheEnd(page, testInfo);
    await expect(explain).toBeFocused();
    const isUncovered = () =>
      explain.evaluate((button) => {
        const { left, top, width, height } = button.getBoundingClientRect();
        return [0.1, 0.5, 0.9].every((part) => button.contains(document.elementFromPoint(left + width * part, top + height / 2)));
      });
    // The panel slides in.
    await expect.poll(isUncovered).toBe(false);

    await page.keyboard.press('Escape');

    await expect(panel(page)).toBeHidden();
    await expect(explain).toBeFocused();
    await expect.poll(isUncovered).toBe(true);
  });

  test('Escape on the page closes the panel while an answer runs, and the answer arrives', async ({ page }, testInfo) => {
    let answer = () => {};
    const asked = new Promise<void>((resolve) => { answer = resolve; });
    await mockApp(page, async (route) => {
      await asked;
      await answered(route);
    });
    await openPanel(page, '/faq');
    await box(page).fill(QUESTION);
    await box(page).press('Enter');
    await expect(panel(page).getByRole('button', { name: 'Stop' })).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(panel(page)).toHaveAttribute('data-state', 'open');
    await page.keyboard.press(tabKey(testInfo));
    await page.keyboard.press(tabKey(testInfo));
    await expect(main(page)).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(panel(page)).toBeHidden();

    answer();
    await page.getByRole('button', { name: 'Assistant' }).first().click();
    await expect(page.getByRole('log')).toContainText('The midpoint');
  });

  test('the button that opened the panel comes back into the window with the focus', async ({ page }, testInfo) => {
    await mockProject(page, {}, answered);
    await page.setViewportSize({ width: 1920, height: 600 });
    await page.goto('/projects/p1');
    const explain = page.getByRole('button', { name: 'Explain this result' });
    await explain.press('Enter');
    await expect(box(page)).toBeFocused();
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect(explain).not.toBeInViewport();

    await tabPastTheEnd(page, testInfo);

    await expect(explain).toBeFocused();
    await expect(explain).toBeInViewport({ ratio: 1 });
  });

  test('over the open menu of the narrow layout Tab goes round in the panel', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 800, height: 600 });
    await page.goto('/about');
    await page.getByRole('button', { name: 'Open menu' }).click();
    await page.getByRole('button', { name: 'Assistant' }).first().click();
    await expect(box(page)).toBeFocused();

    for (const key of [tabKey(testInfo), `Shift+${tabKey(testInfo)}`]) {
      for (let press = 0; press < 5; press++) {
        await page.keyboard.press(key);
        expect(await panel(page).evaluate((dialog) => dialog.contains(document.activeElement)), key).toBe(true);
      }
    }
    await page.keyboard.press('Escape');

    await expect(panel(page)).toBeHidden();
    await expect(page.getByRole('region', { name: 'Mobile navigation' })).toBeVisible();
  });

  test('the rows of the sources are 24 px high', async ({ page }) => {
    await openPanel(page);
    await ask(page);
    const rows = panel(page).getByRole('button', { name: /Reading the result/ });
    await frames(page);
    const [first, second] = [await rows.nth(0).boundingBox(), await rows.nth(1).boundingBox()];
    expect(first!.height).toBeGreaterThanOrEqual(24);
    expect(second!.y).toBeGreaterThanOrEqual(first!.y + first!.height);

    await rows.nth(0).press('Enter');
    await frames(page);
    const link = await panel(page).getByRole('link', { name: 'Open the page' }).boundingBox();
    expect(link!.height).toBeGreaterThanOrEqual(24);
  });
});

test('on a phone the panel keeps the focus', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApp(page, answered);
  await page.goto('/about');
  await page.getByRole('button', { name: 'Open menu' }).click();
  await page.getByRole('button', { name: 'Assistant' }).first().click();
  await expect(box(page)).toBeFocused();

  for (let press = 0; press < 20; press++) {
    await page.keyboard.press(tabKey(testInfo));
    expect(await panel(page).evaluate((dialog) => dialog.contains(document.activeElement))).toBe(true);
  }

  for (const key of ['Tab', 'Shift+Tab']) {
    await box(page).focus();
    await page.keyboard.press(key);
    await expect(panel(page).getByRole('button').and(page.locator(':focus')), key).toBeVisible();
  }
});

/** Seen whole: inside the panel, which is what clips it. A pixel is left to the panel's fractional height. */
async function expectWhole(page: Page, locator: Locator) {
  await expect(async () => {
    await frames(page);
    const [inner, outer] = [await locator.boundingBox(), await panel(page).boundingBox()];
    expect(inner!.y).toBeGreaterThanOrEqual(outer!.y - 1);
    expect(inner!.y + inner!.height).toBeLessThanOrEqual(outer!.y + outer!.height + 1);
  }).toPass({ timeout: 3000 });
}

test('the step of the assistant in the tour opens with its title in sight in a low window', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 256 });
  await mockApp(page, answered);
  await page.goto('/onboarding');
  const title = page.getByRole('heading', { name: 'Ask the assistant' });

  await page.getByRole('button', { name: 'Get Started' }).click();
  for (let step = 2; step < 6; step++) {
    await expect(page.getByText(new RegExp(`^Step ${step} of 7$`))).toBeVisible();
    await expect(page.locator('main h2')).toBeVisible();
    await page.getByRole('button', { name: 'Next' }).click();
  }

  await expect(title).toBeVisible();
  await expect.poll(async () => (await title.boundingBox())!.y + (await title.boundingBox())!.height).toBeLessThan(190);
});

/** A window that gets narrow makes the panel anew, as a sheet with round corners on top: that one is waited for. */
async function lowerTo(page: Page, width: number) {
  await page.setViewportSize({ width, height: 256 });
  if (width < 768) await expect(panel(page)).toHaveClass(/rounded-t-2xl/);
}

const heightOf = async (locator: Locator) => Math.round((await locator.boundingBox())?.height ?? 0);

test('a low window leaves the empty panel room', async ({ page }) => {
  await mockApp(page, answered);
  await openPanel(page);
  await lowerTo(page, 320);
  const empty = panel(page).getByRole('heading', { name: 'Ask about the method or the app' }).locator('..');

  await expect.poll(() => heightOf(empty)).toBeGreaterThanOrEqual(120);
  await empty.scrollIntoViewIfNeeded();
  await expectWhole(page, empty);
});

for (const [width, clearing] of [[320, false], [320, true], [1280, false]] as const) {
  test(`a window ${width} px wide and 256 high leaves the talk room${clearing ? ', also under the question about clearing' : ''}`, async ({ page }, testInfo) => {
    await mockApp(page, answered);
    await openPanel(page);
    await ask(page);
    await box(page).fill('typed');
    await lowerTo(page, width);
    if (clearing) await panel(page).getByRole('button', { name: 'Clear conversation' }).click();

    const log = panel(page).getByRole('log');
    await expect.poll(() => heightOf(log)).toBeGreaterThanOrEqual(120);
    await log.scrollIntoViewIfNeeded();
    await expectWhole(page, log);

    const send = panel(page).getByRole('button', { name: 'Send' });
    await panel(page).locator('button:enabled').first().focus();
    for (let press = 0; press < 12; press++) {
      await expectWhole(page, panel(page).locator(':focus'));
      if (await send.evaluate((button) => button === document.activeElement)) break;
      await page.keyboard.press(tabKey(testInfo));
    }
    await expect(send).toBeFocused();
    if (width === 320) {
      // Round the ends of the panel, which is modal there.
      await page.keyboard.press(tabKey(testInfo));
      await expectWhole(page, panel(page).locator(':focus'));
      await page.keyboard.press(`Shift+${tabKey(testInfo)}`);
      await expect(send).toBeFocused();
      await expectWhole(page, send);
    }
    // End scrolls the panel as a person would: the small print under the box is its last line.
    await close(page).focus();
    await page.keyboard.press('End');
    await expectWhole(page, panel(page).getByText('The assistant can be wrong. Check the result page.'));
    expect(await panel(page).evaluate((dialog) => dialog.scrollWidth <= dialog.clientWidth)).toBe(true);
  });
}

for (const [width, height] of [[844, 390], [640, 360]]) {
  test(`a long conversation is scrolled in its own part of the panel at ${width}x${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const turns = Array.from({ length: 20 }, (_, turn) => [
      { id: `q${turn}`, role: 'user', content: `Question ${turn}`, status: 'done', createdAt: turn },
      { id: `a${turn}`, role: 'assistant', content: `Answer ${turn}`, status: 'done', createdAt: turn },
    ]).flat();
    await page.addInitScript(
      ([key, stored]) => sessionStorage.setItem(key, stored),
      [`assistant-chat:v1:${USER.id}:general`, JSON.stringify(turns)],
    );
    await mockApp(page, answered);
    await openPanel(page);
    await expect(page.getByRole('log')).toContainText('Answer 19');

    expect(await panel(page).evaluate((sheet) => sheet.scrollHeight - sheet.clientHeight)).toBe(0);
  });
}
