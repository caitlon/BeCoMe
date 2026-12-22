import type { Page } from '@playwright/test';
import { test, expect } from './fixtures/base';
import { expectDialogOpened, registerUser, uniqueId, TEST_PASSWORD } from './helpers';

const ROUNDS = 10;
const REGISTER_ROUNDS = 30;
const FORMS = ['old', 'new'] as const;
type Form = (typeof FORMS)[number];
type Probe = { log: string[]; t0: number };

test.describe.configure({ retries: 0, timeout: 600_000 });

const report = (name: string, project: string, data: object) =>
  console.log(`PROBE ${JSON.stringify({ name, project, ...data })}`);

/** Records, inside the page, when a dialog appears, when a key listener is added and what a press meets. */
async function record(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Probe;
    w.log = [];
    w.t0 = performance.now();
    const at = () => (performance.now() - w.t0).toFixed(1);
    const add = document.addEventListener.bind(document);
    document.addEventListener = ((type: string, fn: EventListener, opts?: AddEventListenerOptions) => {
      if (type === 'keydown' && opts?.capture) w.log.push(`listener ${at()}`);
      add(type, fn, opts);
    }) as typeof document.addEventListener;
    const name = (e: Event) => `${e.type} ${at()} ${(e.target as Element | null)?.textContent?.trim().slice(0, 14)}`;
    for (const type of ['pointerdown', 'pointerup', 'click']) add(type, (e) => w.log.push(name(e)), true);
    add('keydown', (e) => w.log.push(`${(e as KeyboardEvent).key} ${at()} toasts=${document.querySelectorAll('ol li').length}`), true);
    let dialog: Element | null = null;
    let nav: Element | null = null;
    new MutationObserver(() => {
      const d = document.querySelector('[role=dialog]');
      if (d !== dialog) w.log.push(`dialog ${d ? 'on' : 'off'} ${at()}`);
      dialog = d;
      const n = document.querySelector('nav');
      if (n !== nav) w.log.push(`nav swapped ${at()}`);
      nav = n;
    }).observe(document, { childList: true, subtree: true });
  });
}

const clear = (page: Page) =>
  page.evaluate(() => {
    const w = window as unknown as Probe;
    w.log.length = 0;
    w.t0 = performance.now();
  });
const read = (page: Page) => page.evaluate(() => (window as unknown as Probe).log.join(' | '));

/** What the network and the console said, for a page that never shows its content. */
function watch(page: Page) {
  const started = Date.now();
  const at = () => Date.now() - started;
  const events: string[] = [];
  const open = new Map<string, number>();
  page.on('console', (m) => events.push(`${at()} ${m.type()} ${m.text().slice(0, 200)}`));
  page.on('pageerror', (e) => events.push(`${at()} pageerror ${e.message.slice(0, 200)}`));
  page.on('framenavigated', (f) => events.push(`${at()} navigated ${f.url()}`));
  page.on('request', (r) => open.set(r.url(), at()));
  page.on('requestfinished', (r) => open.delete(r.url()));
  page.on('response', (r) => {
    if (r.status() >= 400) events.push(`${at()} ${r.status()} ${r.url()}`);
  });
  page.on('requestfailed', (r) => {
    open.delete(r.url());
    events.push(`${at()} failed ${r.url()} ${r.failure()?.errorText}`);
  });
  return { at, state: () => ({ events: events.slice(-25), open: [...open].slice(0, 25) }) };
}

for (let part = 0; part < 15; part++) {
  test(`probe dialog ${part}`, async ({ page, browserName }) => {
    test.skip(browserName !== 'webkit', 'the dialog probe is for webkit');
    await record(page);
    const email = `probe-${uniqueId()}@test.com`;
    await registerUser(page, email, 'Probe', 'User');
    await page.route('**/api/v1/auth/verify-email', (route) => route.fulfill({ json: { message: 'ok' } }));

    const bad: Record<Form, number> = { old: 0, new: 0 };
    const withToast: Record<Form, number> = { old: 0, new: 0 };
    for (let round = 0; round < ROUNDS; round++) {
      for (const form of round % 4 < 2 ? FORMS : [...FORMS].reverse()) {
        await page.context().clearCookies();
        await page.goto('/verify-email?token=probe');
        await page.getByPlaceholder('Enter your password').fill(TEST_PASSWORD);
        await page.getByRole('button', { name: 'Confirm email' }).click();
        await expect(page).toHaveURL('/login', { timeout: 10_000 });
        await page.getByPlaceholder('you@example.com').fill(email);
        await page.getByPlaceholder('Enter your password').fill(TEST_PASSWORD);
        await page.getByRole('button', { name: /sign in/i }).click();
        await expect(page).toHaveURL('/projects', { timeout: 15_000 });
        const button = page.getByRole('button', { name: 'Create Your First Project' });
        await expect(button).toBeVisible({ timeout: 10_000 });
        await clear(page);
        await button.click();

        const dialog = page.getByRole('dialog');
        if (form === 'new') await expectDialogOpened(dialog);
        else await expect(dialog).toBeVisible();
        await page.keyboard.press('Escape');
        const closed = await expect(dialog).toBeHidden({ timeout: 5_000 }).then(() => true, () => false);
        if (!closed) bad[form] += 1;
        const log = await read(page);
        withToast[form] += Number(/ toasts=[1-9]/.test(log));
        if (!closed || round === 0) report('dialog round', browserName, { form, closed, log });
      }
    }
    report('dialog', browserName, { part, rounds: ROUNDS, withToast, bad });
    expect(bad.new).toBe(0);
  });
}

const PAGES = [
  { link: /^About$/i, url: '/about', heading: 'About BeCoMe' },
  { link: /^Docs$/i, url: '/docs', heading: 'Documentation' },
  { link: /^FAQ$/i, url: '/faq', heading: 'Frequently Asked Questions' },
  { link: /Case Studies/i, url: '/case-studies', heading: 'Case Studies' },
];

for (let part = 0; part < 8; part++) {
  test(`probe navbar ${part}`, async ({ browser, browserName }) => {
    test.skip(browserName === 'chromium', 'the navbar probe is for firefox and webkit');
    const count = () => ({ old: 0, new: 0, oldDelayed: 0, newDelayed: 0 });
    const ran = count();
    const bad = count();
    let blank = 0;
    for (let round = 0; round < ROUNDS; round++) {
      for (const form of round % 4 < 2 ? FORMS : [...FORMS].reverse()) {
        const context = await browser.newContext();
        const page = await context.newPage();
        await page.addInitScript(() => localStorage.setItem('become-language', 'en'));
        await record(page);
        const delays: number[] = [];
        const kind = round % 2 ? (`${form}Delayed` as const) : form;
        // Even rounds run as the test does today; odd ones hold a page file for a moment, so
        // that the new page lands around the next click instead of long before it.
        if (round % 2) {
          await page.route(/\/src\/pages\/(About|Documentation|FAQ|CaseStudies)\.tsx/, async (route) => {
            const delay = Math.round(Math.random() * 150);
            delays.push(delay);
            await new Promise((resolve) => setTimeout(resolve, delay));
            await route.continue();
          });
        }
        const seen = watch(page);
        await page.goto('/');
        const nav = page.getByRole('navigation');
        const landed = await expect(nav.first()).toBeVisible({ timeout: 10_000 }).then(() => true, () => false);
        if (!landed) {
          blank += 1;
          report('landing round', browserName, { form, round, ...seen.state() });
          await context.close();
          continue;
        }
        ran[kind] += 1;
        for (const { link, url, heading } of PAGES) {
          await clear(page);
          await nav.getByRole('link', { name: link }).click();
          const next = page.getByRole('heading', { name: heading, level: 1 });
          const moved = await expect(page)
            .toHaveURL(url)
            .then(() => (form === 'new' ? expect(next).toBeVisible() : undefined))
            .then(() => true, () => false);
          if (!moved) {
            bad[kind] += 1;
            report('navbar round', browserName, { form, round, url, delays, log: await read(page) });
            break;
          }
        }
        await context.close();
      }
    }
    report('navbar', browserName, { part, ran, bad, blank });
    expect(bad.new + bad.newDelayed).toBe(0);
  });
}

for (let part = 0; part < 16; part++) {
  test(`probe register ${part}`, async ({ browser, browserName }) => {
    test.skip(browserName !== 'firefox', 'the register probe is for firefox');
    let bad = 0;
    let slowest = 0;
    for (let round = 0; round < REGISTER_ROUNDS; round++) {
      const context = await browser.newContext();
      const page = await context.newPage();
      const seen = watch(page);
      await page.goto('/register');
      const shown = await expect(page.getByPlaceholder('you@example.com'))
        .toBeVisible({ timeout: 10_000 })
        .then(() => true, () => false);
      slowest = Math.max(slowest, seen.at());
      if (!shown) {
        bad += 1;
        const body = await page.locator('body').innerText();
        report('register round', browserName, { round, ...seen.state(), body: body.slice(0, 400) });
      }
      await context.close();
    }
    report('register', browserName, { part, rounds: REGISTER_ROUNDS, bad, slowest });
  });
}
