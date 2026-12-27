import { test, expect } from '@playwright/test';
import { expectContentsToLead, pressAndRecord, SIZES } from './contents';

const CONTENTS = [
  { path: '/docs', section: 'glossary', heading: 'Glossary' },
  { path: '/faq', section: 'results', heading: 'Understanding Results' },
];

for (const size of SIZES) {
  for (const entry of CONTENTS) {
    test(`${entry.path} contents take the focus to #${entry.section} at ${size.width}px`, async ({ page }, testInfo) => {
      await expectContentsToLead(page, testInfo, size, entry);
    });
  }

  test(`contents jump at once for less motion and show no ring after a click at ${size.width}px`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/faq');
    const button = page.getByRole('button', { name: 'Understanding Results' });

    await button.focus();
    const frames = await pressAndRecord(page);
    expect(frames[1]).toBeGreaterThan(0);
    const [end] = frames.slice(-1);
    expect(frames[1]).toBe(end);

    await page.getByRole('button', { name: 'Fuzzy Numbers' }).click();
    const title = page.locator('#fuzzyNumbers h2');
    await expect(title).toBeFocused();
    await expect(title).toHaveCSS('outline-style', 'none');
  });
}

test('a link to a section of the home page jumps in one step for less motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addInitScript(() => {
    const seen: number[] = [];
    Object.assign(window, { seen });
    window.addEventListener('scroll', () => seen.push(window.scrollY));
  });
  await page.goto('/#case-studies');

  await expect(page.locator('#case-studies')).toBeInViewport();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  await page.waitForTimeout(600);
  const positions = await page.evaluate(() => (window as unknown as { seen: number[] }).seen);
  expect(new Set(positions.filter((y) => y > 0)).size).toBe(1);
});

test('the skip link of the home page leads to the start of the content', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => window.scrollTo(0, 1500));
  await page.locator('.skip-to-content').press('Enter');

  await expect(page).toHaveURL(/#main-content$/);
  await expect(page.locator('#main-content')).toBeFocused();
  // The scroll to a section of this page begins 100 ms after the address has changed.
  await page.waitForTimeout(1000);
  await expect(page.getByRole('heading', { level: 1 })).toBeInViewport({ ratio: 1 });
});
