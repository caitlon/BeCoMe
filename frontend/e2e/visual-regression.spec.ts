import { test as base, expect, Locator, Page } from '@playwright/test';

import { registerUser, uniqueId, createProjectAndNavigate, submitOpinion } from './helpers';

/**
 * Create a test fixture that sets theme and disables animations.
 * reducedMotion: 'reduce' disables FuzzyTriangleSVG interval animation
 * and framer-motion transitions.
 */
function createThemeTest(theme: 'light' | 'dark') {
  return base.extend({
    page: async ({ browser, viewport }, use) => {
      // Pass the configured viewport on: a bare newContext() would drop it, and a
      // describe's test.use({ viewport }) would have no effect.
      const context = await browser.newContext({
        reducedMotion: 'reduce',
        viewport,
      });
      const page = await context.newPage();
      await page.addInitScript((t: string) => {
        // The app reads its theme from `become-theme` (main.tsx wires ThemeProvider
        // with that storageKey); seeding `vite-ui-theme` here was a no-op that left
        // the dark tests rendering in the default light theme.
        localStorage.setItem('become-theme', t);
      }, theme);
      await use(page);
      await context.close();
    },
  });
}

const CONFIDENCE_HINT =
  'Half the distance between the mean and the median. It does not say whether the experts agree with each other.';

// `resultsInView: false` is for a narrow screen, where the Results tab is not the one
// showing after the save, so the results heading is not visible until that tab is opened.
async function createProjectWithOpinion(page: Page, { resultsInView = true } = {}) {
  await createProjectAndNavigate(page, `VR Project ${Date.now()}`);
  await submitOpinion(page, 'VR Expert', ['30', '50', '70']);
  await expect(page.getByText('Opinion saved', { exact: true })).toBeVisible({
    timeout: 5000,
  });

  // The "Opinion saved" toast never auto-dismisses (shadcn TOAST_REMOVE_DELAY is
  // ~16 min), so close it explicitly to keep it out of the whole-page snapshots.
  await page.locator('[toast-close]').click();
  await expect(page.getByText('Opinion saved', { exact: true })).toBeHidden();

  if (resultsInView) {
    await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({
      timeout: 10000,
    });
  }
}

// Every positive shot below is followed by the same shot, same name and options, under
// `.not`, after one letter of a word on the page has changed. The comparison is exact, so the
// negated check must pass; if it ever fails, a one-word change has stopped failing the test.
//
// The negated check never writes or overwrites a snapshot file, in any --update-snapshots
// mode, and it fails when the baseline is missing (Playwright 1.65.1, the matcher in
// node_modules/playwright/lib/matchers/expect.js: `handleMissingNegated` and the `isNot`
// branch of `toHaveScreenshot`). The positive shot just before it guards against the negated
// check passing on a page that was not ready. Under the regeneration workflow
// (--update-snapshots=all) the positive shot rewrites the baseline with the unchanged page,
// and the negated check compares the changed page against it and writes nothing.

/**
 * Change one letter of the first word of four or more letters under `target`, in the browser.
 *
 * One letter is the smallest visible change to a word: the case is kept and the letter moves
 * one place along the alphabet, so the word keeps about its width and only a few pixels move.
 * That is the hardest word change to see, which makes it the right one to prove the shot
 * catches. Callers pass small body text in the shot, not a heading: a changed
 * letter in large type moves many more pixels, so it would still fail the shot after the
 * tolerance had been loosened enough to let a small-text change through. The text of `target`
 * is compared before and after, so a helper that found no word to change fails the test
 * instead of letting the negated shot pass on an untouched page.
 */
async function changeOneWord(target: Locator): Promise<void> {
  const { before, after } = await target.evaluate((element: HTMLElement) => {
    const before = element.textContent ?? '';
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.nodeValue ?? '';
      const match = /[A-Za-z]{4,}/.exec(text);
      if (!match) continue;
      const index = match.index + 1;
      const letter = text[index];
      const base = letter === letter.toUpperCase() ? 65 : 97;
      const next = String.fromCharCode(base + ((letter.charCodeAt(0) - base + 1) % 26));
      node.nodeValue = text.slice(0, index) + next + text.slice(index + 1);
      break;
    }
    return { before, after: element.textContent ?? '' };
  });
  expect(after).not.toBe(before);
}

/**
 * Take the shot, then prove a one-word change fails it.
 *
 * Both calls live here so the positive and the negated shot cannot drift apart: same
 * `name`, same options. A page shot outside full-page mode first checks that the word is
 * inside the viewport, since a change below the fold would not reach the shot and the
 * negated check would fail for the wrong reason. A full-page or element shot needs no such
 * check, because both capture the whole subject. `fullPage` only means something for a Page
 * subject, so a Locator subject given it throws instead of dropping it.
 */
async function expectShotCatchesOneWord(
  subject: Page | Locator,
  name: string,
  wordTarget: Locator,
  options: { fullPage?: boolean } = {},
): Promise<void> {
  const isPage = 'goto' in subject;
  if (!isPage && options.fullPage) {
    throw new Error('expectShotCatchesOneWord: fullPage applies to a Page, not a Locator');
  }
  if (isPage) {
    await expect(subject).toHaveScreenshot(name, options);
    if (!options.fullPage) await expect(wordTarget).toBeInViewport();
  } else {
    await expect(subject).toHaveScreenshot(name);
  }
  await changeOneWord(wordTarget);
  if (isPage) {
    await expect(subject).not.toHaveScreenshot(name, options);
  } else {
    await expect(subject).not.toHaveScreenshot(name);
  }
}

// --- Both themes ---

// The last names show in the navigation bar, so they are part of the baselines.
const THEMES = [
  { theme: 'light', title: 'Light Theme', triangleUser: 'Light', centroidUser: 'Centroid' },
  { theme: 'dark', title: 'Dark Theme', triangleUser: 'Dark', centroidUser: 'CenDark' },
] as const;

for (const { theme, title, triangleUser, centroidUser } of THEMES) {
  const themeTest = createThemeTest(theme);

  themeTest.describe(`Visual Regression: ${title}`, () => {
    themeTest('landing page hero', async ({ page }) => {
      await page.goto('/');
      await page.waitForLoadState('networkidle');

      const svg = page.locator('svg[role="img"]').first();
      await expect(svg).toBeVisible();

      await expectShotCatchesOneWord(
        page,
        `landing-hero-${theme}.png`,
        // The nav link is small body text (14px) in the 1280x720 shot.
        page
          .getByRole('navigation', { name: 'Main navigation' })
          .getByRole('link', { name: 'About', exact: true }),
      );
    });

    themeTest('case study budget page', async ({ page }) => {
      // The footer shows the current year, and a full-page shot holds the footer.
      await page.clock.setFixedTime(new Date('2026-06-15T12:00:00Z'));
      await page.goto('/case-study/budget');
      await page.waitForLoadState('networkidle');

      await expect(page.getByRole('heading').first()).toBeVisible();

      await expectShotCatchesOneWord(
        page,
        `case-study-budget-${theme}.png`,
        // The methodology paragraph is small body text (text-sm).
        page.getByText(
          'Each expert provided their opinion as a fuzzy triangular number with three values',
        ),
        { fullPage: true },
      );
    });

    themeTest('project results: triangle visualization', async ({ page }) => {
      const email = `vr-tri-${theme}-${uniqueId()}@test.com`;
      await registerUser(page, email, 'VR', triangleUser);
      await createProjectWithOpinion(page);

      const triangleTab = page.getByRole('tab', { name: /triangle/i });
      await triangleTab.click();
      await expect(triangleTab).toHaveAttribute('aria-selected', 'true');

      await expectShotCatchesOneWord(
        page,
        `project-results-triangle-${theme}.png`,
        // The confidence hint is text-xs and sits in view in both tabs.
        page.getByText(CONFIDENCE_HINT, { exact: true }),
      );
    });

    themeTest('project results: centroid chart', async ({ page }) => {
      const email = `vr-cen-${theme}-${uniqueId()}@test.com`;
      await registerUser(page, email, 'VR', centroidUser);
      await createProjectWithOpinion(page);

      const centroidTab = page.getByRole('tab', { name: /centroid/i });
      await centroidTab.click();
      await expect(centroidTab).toHaveAttribute('aria-selected', 'true');

      // The chart draws its opinions as buttons; wait for the first
      await expect(page.getByRole('figure').getByRole('button').first()).toBeVisible({ timeout: 5000 });

      await expectShotCatchesOneWord(
        page,
        `project-results-centroid-${theme}.png`,
        // The confidence hint is text-xs and sits in view in both tabs.
        page.getByText(CONFIDENCE_HINT, { exact: true }),
      );
    });
  });
}

// --- Mobile ---

const lightTest = createThemeTest('light');

lightTest.describe('Visual Regression: Mobile', () => {
  lightTest.use({ viewport: { width: 430, height: 932 } });

  lightTest('project results: triangle chart on a narrow screen', async ({ page }) => {
    const email = `vr-tri-mobile-${uniqueId()}@test.com`;
    await registerUser(page, email, 'VR', 'Mobile');
    await createProjectWithOpinion(page, { resultsInView: false });

    await page.getByRole('tab', { name: 'Results' }).click();
    await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({
      timeout: 10000,
    });
    const triangleTab = page.getByRole('tab', { name: /triangle/i });
    await triangleTab.click();
    await expect(triangleTab).toHaveAttribute('aria-selected', 'true');

    // Shoot the Visualization card rather than the viewport, so the shot does not
    // depend on the scroll position. It holds the chart and the checkbox.
    const panel = page.getByRole('tabpanel', { name: /triangle/i });
    await expect(panel.getByRole('checkbox')).toBeVisible();
    const card = panel.locator('xpath=ancestor::div[contains(@class, "rounded-lg")][1]');
    await expectShotCatchesOneWord(
      card,
      'project-results-triangle-mobile-light.png',
      // The checkbox label is text-xs and inside the card.
      card.getByText('Show individual opinions', { exact: true }),
    );
  });
});
