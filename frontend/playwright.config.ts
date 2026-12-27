import { defineConfig, devices } from '@playwright/test';

// scripts/ci/e2e-local.sh gives each run a port of its own; CI and a bare run take 8080.
const BASE_URL = `https://localhost:${process.env.E2E_PORT ?? 8080}`;

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  // Two, and four was measured and rejected. The runner advertises four cores but has
  // two physical ones behind them, and a browser per worker does not fit in a
  // hyperthread sibling: at four workers the summed test time went from 1049 seconds
  // to 1787, so 70% more work bought 13% less wall clock. Six webkit tests also began
  // failing on the timeout, which is what that inflation looks like from the inside.
  // More parallelism here needs more machines, not more workers on this one.
  workers: process.env.CI ? 2 : undefined,
  // `list` alongside `html`: the HTML report is written to a directory that CI only
  // uploads when a test failed at least once, so a green run left no record of where its nine
  // minutes went. `list` prints a line and a duration per test into the job log,
  // which is what makes the slow projects visible without re-running anything.
  reporter: [['list'], ['html']],
  // Exact comparison: any changed pixel fails, except one that pixelmatch reads as
  // anti-aliasing on an edge. A changed word or icon still moves enough solid pixels to
  // fail (counts below). The CI image renders the same page to identical bytes every time
  // (on 2026-12-06 all 27 renders of the nine baselines, three runs of the regeneration
  // workflow, matched each other and the committed files with 0 differing pixels), so
  // there is no noise to allow for. A ratio or a pixel allowance let a word or an icon
  // change pass: a removed icon counted 29 to 34 pixels and "members" becoming "member"
  // 47 to 51 at threshold 0.2, both under the old 1%.
  expect: {
    toHaveScreenshot: {
      maxDiffPixels: 0,
      threshold: 0,
      animations: 'disabled',
    },
  },
  use: {
    // HTTPS, because the session cookies carry the __Host- prefix and browsers only
    // honour it on a Secure cookie. WebKit will not even store one over plain
    // http://localhost. The certificate is self-signed and regenerated on demand
    // (scripts/e2e-cert.mjs), so the error it raises is expected and ignored here.
    baseURL: BASE_URL,
    ignoreHTTPSErrors: true,
    // English in every context, those of browser.newContext() too, whatever the browser's locale.
    // It is written once, when the context opens, so a spec can switch the language and keep it.
    // The specs on built-app.ts serve another origin, which this does not reach.
    storageState: {
      cookies: [],
      origins: [{ origin: BASE_URL, localStorage: [{ name: 'become-language', value: 'en' }] }],
    },
    // Chromium keeps the trace of the first retry. Tracing every attempt took its tests on the
    // CI runner from about 120 s to 171 and 212 s. In Firefox and WebKit, which trace every
    // attempt below, it adds about a fifth, and their shards still end before the Python tests.
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
      testIgnore: /visual-regression|wcag-audit|docs-screenshots/,
    },
    // Firefox and WebKit get twice the default timeout, because they are that much
    // slower on the same specs: summed over one CI run, chromium spends 225 seconds
    // where firefox spends 304 and webkit 442. At two workers webkit's slowest test
    // finished in 26.7s against the 30s default, so the margin was three seconds and
    // it was the worker count holding it, not the app. Going to four workers pushed
    // webkit to 32.7s and firefox to 30.7s, and six tests failed on the timeout alone.
    // The number belongs to the browser rather than to how the run was scheduled.
    //
    // Both also trace every attempt and keep the failed ones. The tests that pass only on a
    // retry have all been in these two, and the trace of the retry shows nothing wrong.
    {
      name: 'firefox',
      use: { ...devices['Desktop Firefox'], trace: 'retain-on-failure' },
      testIgnore: /visual-regression|wcag-audit|docs-screenshots/,
      timeout: 60_000,
    },
    {
      name: 'webkit',
      use: { ...devices['Desktop Safari'], trace: 'retain-on-failure' },
      testIgnore: /visual-regression|wcag-audit|docs-screenshots/,
      timeout: 60_000,
    },
    {
      name: 'wcag-audit',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /wcag-audit/,
    },
    {
      name: 'visual-regression',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /visual-regression/,
    },
    // Illustrations for the documentation site, not a check. It writes PNGs into
    // `docs/user/img/`, so every entry point that matters names it explicitly: CI and
    // `scripts/ci/e2e-local.sh` both pass `--project=`. A bare `npm run test:e2e` does
    // run it, along with every other project, and would overwrite the tracked images
    // with a local render. Same shape as `wcag-audit` and `visual-regression` above.
    {
      name: 'docs-screenshots',
      use: { ...devices['Desktop Chrome'] },
      testMatch: /docs-screenshots/,
    },
  ],
  webServer: {
    // dev:e2e mints the certificate first; plain `dev` would come up on HTTP and every
    // authenticated test would fail on a cookie the browser refused to store.
    command: 'npm run dev:e2e',
    url: BASE_URL,
    ignoreHTTPSErrors: true,
    // Never a server that is already there: it may serve another checkout.
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
