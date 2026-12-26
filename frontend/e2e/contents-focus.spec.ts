import { test, expect, type Page } from '@playwright/test';
import { tabKey } from './tab-key';

const SIZES = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
];

const CONTENTS = [
  { path: '/docs', section: 'glossary', heading: 'Glossary' },
  { path: '/docs', section: 'assistant', heading: 'Assistant' },
  { path: '/faq', section: 'results', heading: 'Understanding Results' },
];

/** The scroll position in each of the frames that follow a press of Enter. */
async function pressAndRecord(page: Page) {
  await page.evaluate(() => {
    const seen = new Promise<number[]>((resolve) => {
      const frames: number[] = [];
      const record = () => {
        frames.push(window.scrollY);
        if (frames.length < 90) requestAnimationFrame(record);
        else resolve(frames);
      };
      window.addEventListener('keydown', () => requestAnimationFrame(record), { once: true });
    });
    Object.assign(window, { seen });
  });
  await page.keyboard.press('Enter');
  return page.evaluate(() => (window as unknown as { seen: Promise<number[]> }).seen);
}

for (const size of SIZES) {
  for (const { path, section, heading } of CONTENTS) {
    test(`${path} contents take the focus to #${section} at ${size.width}px`, async ({ page }, testInfo) => {
      // Only a build with the flag has the assistant, and with it its section of the docs.
      test.skip(section === 'assistant' && process.env.VITE_ASSISTANT_ENABLED !== 'true');
      await page.setViewportSize(size);
      await page.goto(path);
      const contents = page.getByRole('navigation', { name: /Table of Contents|Categories/ });
      const button = contents.getByRole('button', { name: heading });

      // The section of the assistant arrives after the page and would end the smooth scroll that is measured.
      await page.waitForLoadState('networkidle');
      await button.focus();
      const frames = await pressAndRecord(page);

      const title = page.locator(`#${section} h2`).first();
      await expect(title).toBeFocused();
      // In WebKit on the runner the first frame after the press takes so long that the second is the end already.
      if (testInfo.project.name !== 'webkit') expect(frames[1]).not.toBe(frames[frames.length - 1]);
      expect((await title.boundingBox())!.y).toBeGreaterThanOrEqual(65);
      await expect(title).toBeInViewport();
      await expect(title).toHaveCSS('outline-style', 'solid');
      await expect(button).toHaveAttribute('aria-current', 'true');

      await page.keyboard.press(tabKey(testInfo));
      const after = await page.evaluate((id) => {
        const target = document.getElementById(id)!;
        const active = document.activeElement!;
        return target.contains(active) || !!(target.compareDocumentPosition(active) & Node.DOCUMENT_POSITION_FOLLOWING);
      }, section);
      expect(after).toBe(true);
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
