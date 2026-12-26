import { expect, type Locator, type Page } from '@playwright/test';

import { bestPaintedContrast, boxOf, paintedContrast, settled } from './contrast';

/** What the specs of the forms share. */

/**
 * From here on, keeps the description each control has at the moment the focus reaches it, which is
 * what a screen reader reads out with it.
 */
export async function listenToTheFocus(page: Page) {
  await page.evaluate(() => {
    const heard: string[] = [];
    document.addEventListener('focusin', (event) => {
      const ids = (event.target as Element).getAttribute('aria-describedby')?.split(' ') ?? [];
      heard.push(ids.map((id) => document.getElementById(id)?.textContent).join(' '));
    });
    Object.assign(window, { heard });
  });
  return () => page.evaluate(() => (window as unknown as { heard: string[] }).heard);
}

/**
 * Presses Tab until the field has the focus, then types into it. A button may stand between two
 * fields, and Chromium and Firefox stop on it where WebKit does not.
 */
export async function tabAndType(page: Page, field: Locator, text: string) {
  await expect(async () => {
    await page.keyboard.press('Tab');
    expect(await field.evaluate((element) => element === document.activeElement)).toBe(true);
  }).toPass();
  await page.keyboard.type(text);
}

/** WCAG 1.4.11: what tells a state apart needs 3:1. */
const MARK = 3;

/** The left border of a box against what lies outside it. */
async function expectBorder(page: Page, target: Locator, what: string) {
  await target.scrollIntoViewIfNeeded();
  await settled(target);
  const { left, midY } = await boxOf(target);
  expect(await paintedContrast(page, { x: left, y: midY }, { x: left - 4, y: midY }), what).toBeGreaterThanOrEqual(MARK);
}

/** The ring of a `CircleAlert` against the surface left of it: the best pixel across its left edge. */
async function expectIcon(page: Page, icon: Locator, what: string) {
  await icon.scrollIntoViewIfNeeded();
  await settled(icon);
  const { left, midY } = await boxOf(icon);
  const across = [0, 1, 2, 3].map((step) => ({ x: left + step, y: midY }));
  expect(await bestPaintedContrast(page, across, { x: left - 3, y: midY }), what).toBeGreaterThanOrEqual(MARK);
}

export async function expectMarks(page: Page, strip: Locator, field: string) {
  // A field with the focus shows its ring where the border is read, and on a page with one field
  // that one has it.
  await page.locator(`#${field}`).blur();
  await expectBorder(page, page.locator(`#${field}`), 'border of the field');
  await expectBorder(page, strip, 'border of the strip');
  await expectIcon(page, page.locator(`div.relative:has(#${field}) > span svg`), 'icon in the field');
  await expectIcon(page, page.locator(`#${field}-error svg`), 'icon of the message');
  await expectIcon(page, strip.locator('svg'), 'icon of the strip');
}
