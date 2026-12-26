import { test, expect, type Locator, type Page } from '@playwright/test';

import { boxOf, paintedContrast, settled } from './contrast';
import { createProjectAndNavigate, registerUser, submitOpinion, uniqueId } from './helpers';

/** The mark of what has the focus and of what is selected, at 3:1 on the pixels of the page (WCAG 1.4.11, 2.4.7). */

const MARK = 3;

/** Bring the keyboard focus onto the control with a key, as a person does. */
async function tabOnto(page: Page, control: Locator) {
  await control.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(control).toBeFocused();
  await settled(control);
}

/** A project with one opinion, its results on the screen. */
async function openResults(page: Page, theme: string) {
  await registerUser(page, `marks-${theme}-${uniqueId()}@test.com`, 'Mark', 'Reader');
  await createProjectAndNavigate(page, 'Marks');
  await submitOpinion(page, 'Expert', ['30', '50', '70']);
  await expect(page.getByRole('heading', { name: /Best Compromise/ })).toBeVisible({ timeout: 10000 });
}

for (const theme of ['light', 'dark'] as const) {
  test.describe(`Marks: ${theme} theme`, () => {
    test.beforeEach(async ({ page }) => {
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.addInitScript((value) => localStorage.setItem('become-theme', value), theme);
    });

    for (const { path, buttons } of [
      { path: '/', buttons: 1 },
      { path: '/about', buttons: 2 },
      { path: '/faq', buttons: 2 },
    ]) {
      test(`the ring of the buttons on the band of ${path}`, async ({ page }) => {
        await page.goto(path);
        await expect(page.locator('html')).toHaveClass(theme);
        const links = page.locator('.bg-inverse').getByRole('link');
        await expect(links).toHaveCount(buttons);
        for (const link of await links.all()) {
          await tabOnto(page, link);
          const { left, midY } = await boxOf(link);
          const ring = { x: left - 3, y: midY };
          expect(await paintedContrast(page, ring, { x: left - 8, y: midY }), 'ring against the band').toBeGreaterThanOrEqual(MARK);
        }
      });
    }

    test('the selected tab and the row of a menu on the projects page', async ({ page }) => {
      await registerUser(page, `marks-tabs-${theme}-${uniqueId()}@test.com`, 'Mark', 'Reader');
      const expectRowMark = async (row: Locator) => {
        await expect(row).toBeFocused();
        await settled(row);
        const { left, midY } = await boxOf(row);
        expect(await paintedContrast(page, { x: left + 0.5, y: midY }, { x: left + 4, y: midY })).toBeGreaterThanOrEqual(MARK);
      };
      const selected = await boxOf(page.getByRole('tab', { selected: true }));
      const other = await boxOf(page.getByRole('tab', { selected: false }));
      const line = { x: selected.midX, y: selected.bottom - 1 };
      expect(await paintedContrast(page, line, { x: selected.midX, y: selected.bottom - 5 })).toBeGreaterThanOrEqual(MARK);
      expect(await paintedContrast(page, line, { x: other.midX, y: other.bottom - 1 })).toBeGreaterThanOrEqual(MARK);

      // By mouse first: once a key has opened the menu, the browser treats every row as reached by keyboard
      const account = page.getByRole('button', { name: /Mark/ });
      await account.click();
      await page.getByRole('menuitem').last().hover();
      expect(await page.getByRole('menuitem').last().evaluate((row) => row.matches(':focus-visible'))).toBe(false);
      await expectRowMark(page.getByRole('menuitem').last());
      await page.keyboard.press('Escape');

      await account.focus();
      await page.keyboard.press('Enter');
      await expectRowMark(page.getByRole('menuitem').first());
    });

    test('the selected chart, and a badge that does not answer the mouse', async ({ page }) => {
      await openResults(page, theme);
      const badge = page.getByText('Result', { exact: true });
      const fill = await badge.evaluate((element) => getComputedStyle(element).backgroundColor);
      await badge.hover();
      await settled(badge);
      await expect(badge).toHaveCSS('background-color', fill);

      const tab = page.getByRole('tab', { name: 'Landscape' });
      await tab.scrollIntoViewIfNeeded();
      const { left, midY } = await boxOf(tab);
      const edge = { x: left + 0.5, y: midY };
      expect(await paintedContrast(page, edge, { x: left - 2, y: midY }), 'against the list').toBeGreaterThanOrEqual(MARK);
      expect(await paintedContrast(page, edge, { x: left + 4, y: midY }), 'against its inside').toBeGreaterThanOrEqual(MARK);
    });

    test('the dots of the tour', async ({ page }) => {
      await registerUser(page, `marks-tour-${theme}-${uniqueId()}@test.com`);
      await page.goto('/onboarding');
      await page.getByRole('button', { name: 'Go to step 3' }).click();
      for (const step of [1, 3, 5]) {
        const dot = page.getByRole('button', { name: `Go to step ${step}` }).locator('span');
        await settled(dot);
        const { midX, midY, top } = await boxOf(dot);
        expect(await paintedContrast(page, { x: midX, y: midY }, { x: midX, y: top - 3 })).toBeGreaterThanOrEqual(MARK);
      }
    });
  });
}
