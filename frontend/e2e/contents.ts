import { expect, type Page, type TestInfo } from '@playwright/test';
import { tabKey } from './tab-key';

/** What the specs of a page's table of contents share. Nothing of it needs the API. */

export const SIZES = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
];

interface Entry {
  readonly path: string;
  /** The id of the section and the name of its button in the contents. */
  readonly section: string;
  readonly heading: string;
}

/** The scroll position in each of the frames that follow a press of Enter. */
export async function pressAndRecord(page: Page) {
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

/** Presses the button of a section in the contents and checks that the focus and the page go there. */
export async function expectContentsToLead(
  page: Page,
  testInfo: TestInfo,
  size: (typeof SIZES)[number],
  { path, section, heading }: Entry,
) {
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
}
