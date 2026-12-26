import { test, expect, type Page } from '@playwright/test';
import { mockProject } from './project-app';

const WORDS = {
  en: { project: 'Project: Budget - BeCoMe', projects: 'Projects - BeCoMe' },
  cs: { project: 'Projekt: Budget - BeCoMe', projects: 'Projekty - BeCoMe' },
};

const after = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

declare global {
  interface Window {
    announced: string[];
  }
}

/** Opens the project from the list, and notes every text the page announcer holds from then on. */
async function openFromList(page: Page, language: 'en' | 'cs') {
  await page.addInitScript((chosen) => localStorage.setItem('become-language', chosen), language);
  await page.goto('/projects');
  const link = page.getByRole('link', { name: 'Budget' });
  await expect(link).toBeVisible();
  await page.evaluate(() => {
    window.announced = [];
    const announcer = document.querySelector('output[aria-atomic="true"].sr-only')!;
    new MutationObserver(() => {
      if (announcer.textContent) window.announced.push(announcer.textContent);
    }).observe(announcer, { childList: true, characterData: true, subtree: true });
  });
  await link.click();
}

const announced = (page: Page) => page.evaluate(() => window.announced);

// Not toBeFocused(), which also wants the window in front: headless Firefox on the CI runner never is.
const focusedId = (page: Page) => page.evaluate(() => document.activeElement?.id);

for (const language of ['en', 'cs'] as const) {
  const words = WORDS[language];

  for (const wait of [0, 1500]) {
    test(`a project that loads in ${wait} ms is announced once by its name in ${language}`, async ({ page }) => {
      await mockProject(page);
      await page.route('**/api/v1/projects/p1', async (route) => {
        await after(wait);
        await route.fallback();
      });

      await openFromList(page, language);

      await expect.poll(() => announced(page)).toEqual([words.project]);
      expect(await focusedId(page)).toBe('main-content');
      // The announcer waits 100 ms before it speaks: a second text would come within this pause.
      await page.waitForTimeout(500);
      expect(await announced(page)).toEqual([words.project]);
    });
  }

  test(`a project that cannot be opened announces only the list it returns to in ${language}`, async ({ page }) => {
    await mockProject(page);
    await page.route('**/api/v1/projects/p1', async (route) => {
      await after(1000);
      await route.fulfill({ status: 404, json: { detail: 'gone' } });
    });

    await openFromList(page, language);

    await expect(page).toHaveURL('/projects');
    await expect.poll(() => announced(page)).toEqual([words.projects]);
    expect(await focusedId(page)).toBe('main-content');
  });
}
