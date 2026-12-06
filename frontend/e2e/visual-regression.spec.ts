import { test as base, expect, Locator, Page } from '@playwright/test';

import { registerUser, uniqueId } from './helpers';

/**
 * Create a test fixture that sets theme and disables animations.
 * reducedMotion: 'reduce' disables FuzzyTriangleSVG interval animation,
 * Recharts scatter animation, and framer-motion transitions.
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
        localStorage.setItem('become-language', 'en');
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

const lightTest = createThemeTest('light');
const darkTest = createThemeTest('dark');

// `resultsInView: false` is for a narrow screen, where the Results tab is not the one
// showing after the save, so the results heading is not visible until that tab is opened.
async function createProjectWithOpinion(page: Page, { resultsInView = true } = {}) {
  const projectName = `VR Project ${Date.now()}`;
  await page.getByRole('button', { name: 'Create Your First Project' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();

  await dialog.getByPlaceholder('Enter project name').fill(projectName);
  await dialog.getByLabel('Unit').fill('%');
  await dialog.getByRole('button', { name: 'Create Project' }).click();
  await expect(dialog).toBeHidden({ timeout: 10000 });

  await page.getByRole('link', { name: projectName }).click();
  await expect(page).toHaveURL(/\/projects\//, { timeout: 10000 });

  await page.getByLabel('Position').first().fill('VR Expert');
  await page.getByLabel('Lower (pessimistic)').first().fill('30');
  await page.getByLabel('Peak (most preferred)').first().fill('50');
  await page.getByLabel('Upper (optimistic)').first().fill('70');

  await page.getByRole('button', { name: 'Save Opinion' }).click();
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
 * catches. The text of `target` is compared before and after, so a helper that found no word
 * to change fails the test instead of letting the negated shot pass on an untouched page.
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

// --- Light Theme ---

lightTest.describe('Visual Regression: Light Theme', () => {
  lightTest('landing page hero', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');

    const svg = page.locator('svg[role="img"]').first();
    await expect(svg).toBeVisible();

    await expect(page).toHaveScreenshot('landing-hero-light.png');

    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toBeInViewport();
    await changeOneWord(heading);
    await expect(page).not.toHaveScreenshot('landing-hero-light.png');
  });

  lightTest('case study budget page', async ({ page }) => {
    await page.goto('/case-study/budget');
    await page.waitForLoadState('networkidle');

    await expect(page.getByRole('heading').first()).toBeVisible();

    await expect(page).toHaveScreenshot('case-study-budget-light.png', {
      fullPage: true,
    });

    await changeOneWord(page.getByRole('heading', { level: 1 }));
    await expect(page).not.toHaveScreenshot('case-study-budget-light.png', {
      fullPage: true,
    });
  });

  lightTest('project results: triangle visualization', async ({ page }) => {
    const email = `vr-tri-light-${uniqueId()}@test.com`;
    await registerUser(page, email, 'VR', 'Light');
    await createProjectWithOpinion(page);

    const triangleTab = page.getByRole('tab', { name: /triangle/i });
    await triangleTab.click();
    await expect(triangleTab).toHaveAttribute('aria-selected', 'true');

    await expect(page).toHaveScreenshot('project-results-triangle-light.png');

    const heading = page.getByRole('heading', { name: 'Visualization', exact: true });
    await expect(heading).toBeInViewport();
    await changeOneWord(heading);
    await expect(page).not.toHaveScreenshot('project-results-triangle-light.png');
  });

  lightTest('project results: centroid chart', async ({ page }) => {
    const email = `vr-cen-light-${uniqueId()}@test.com`;
    await registerUser(page, email, 'VR', 'Centroid');
    await createProjectWithOpinion(page);

    const centroidTab = page.getByRole('tab', { name: /centroid/i });
    await centroidTab.click();
    await expect(centroidTab).toHaveAttribute('aria-selected', 'true');

    // Wait for Recharts scatter plot to render
    await expect(page.locator('.recharts-scatter')).toBeVisible({ timeout: 5000 });

    await expect(page).toHaveScreenshot('project-results-centroid-light.png');

    const heading = page.getByRole('heading', { name: 'Visualization', exact: true });
    await expect(heading).toBeInViewport();
    await changeOneWord(heading);
    await expect(page).not.toHaveScreenshot('project-results-centroid-light.png');
  });
});

// --- Mobile ---

lightTest.describe('Visual Regression: Mobile', () => {
  lightTest.use({ viewport: { width: 430, height: 932 } });

  lightTest('project results: triangle legend on a narrow screen', async ({ page }) => {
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
    // depend on the scroll position. It holds the legend row and the checkbox.
    const panel = page.getByRole('tabpanel', { name: /triangle/i });
    await expect(panel.getByRole('checkbox')).toBeVisible();
    const card = panel.locator('xpath=ancestor::div[contains(@class, "rounded-lg")][1]');
    await expect(card).toHaveScreenshot('project-results-triangle-mobile-light.png');

    await changeOneWord(card.getByRole('heading', { name: 'Visualization', exact: true }));
    await expect(card).not.toHaveScreenshot('project-results-triangle-mobile-light.png');
  });
});

// --- Dark Theme ---

darkTest.describe('Visual Regression: Dark Theme', () => {
  darkTest('landing page hero', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');

    const svg = page.locator('svg[role="img"]').first();
    await expect(svg).toBeVisible();

    await expect(page).toHaveScreenshot('landing-hero-dark.png');

    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toBeInViewport();
    await changeOneWord(heading);
    await expect(page).not.toHaveScreenshot('landing-hero-dark.png');
  });

  darkTest('case study budget page', async ({ page }) => {
    await page.goto('/case-study/budget');
    await page.waitForLoadState('networkidle');

    await expect(page.getByRole('heading').first()).toBeVisible();

    await expect(page).toHaveScreenshot('case-study-budget-dark.png', {
      fullPage: true,
    });

    await changeOneWord(page.getByRole('heading', { level: 1 }));
    await expect(page).not.toHaveScreenshot('case-study-budget-dark.png', {
      fullPage: true,
    });
  });

  darkTest('project results: triangle visualization', async ({ page }) => {
    const email = `vr-tri-dark-${uniqueId()}@test.com`;
    await registerUser(page, email, 'VR', 'Dark');
    await createProjectWithOpinion(page);

    const triangleTab = page.getByRole('tab', { name: /triangle/i });
    await triangleTab.click();
    await expect(triangleTab).toHaveAttribute('aria-selected', 'true');

    await expect(page).toHaveScreenshot('project-results-triangle-dark.png');

    const heading = page.getByRole('heading', { name: 'Visualization', exact: true });
    await expect(heading).toBeInViewport();
    await changeOneWord(heading);
    await expect(page).not.toHaveScreenshot('project-results-triangle-dark.png');
  });

  darkTest('project results: centroid chart', async ({ page }) => {
    const email = `vr-cen-dark-${uniqueId()}@test.com`;
    await registerUser(page, email, 'VR', 'CenDark');
    await createProjectWithOpinion(page);

    const centroidTab = page.getByRole('tab', { name: /centroid/i });
    await centroidTab.click();
    await expect(centroidTab).toHaveAttribute('aria-selected', 'true');

    await expect(page.locator('.recharts-scatter')).toBeVisible({ timeout: 5000 });

    await expect(page).toHaveScreenshot('project-results-centroid-dark.png');

    const heading = page.getByRole('heading', { name: 'Visualization', exact: true });
    await expect(heading).toBeInViewport();
    await changeOneWord(heading);
    await expect(page).not.toHaveScreenshot('project-results-centroid-dark.png');
  });
});
