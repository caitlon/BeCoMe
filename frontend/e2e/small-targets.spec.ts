import { test, expect } from '@playwright/test';
import { mockProject } from './project-app';

/** What is drawn smaller takes a press on 24 by 24 px, WCAG 2.5.8. */

test('the checkbox takes a press beside its box', async ({ page }) => {
  await mockProject(page);
  await page.goto('/projects/p1');
  await page.getByRole('tab', { name: 'Triangle' }).click();
  const checkbox = page.getByRole('checkbox', { name: 'Show individual opinions' });
  expect((await checkbox.boundingBox())!.width).toBe(16);

  let checked = await checkbox.isChecked();
  // Outside the box, which ends 8 px from its middle, and inside the 12 px that take a press.
  for (const [across, down] of [[-10, 0], [10, 0], [0, -10], [0, 10]]) {
    await checkbox.click({ position: { x: 7 + across, y: 7 + down } });
    checked = !checked;
    await expect(checkbox).toBeChecked({ checked });
  }
});

for (const { path, links } of [
  { path: '/about', links: 'footer li a' },
  { path: '/', links: 'main a[href="/about"]' },
  { path: '/terms', links: 'main a[href^="mailto:"]' },
]) {
  test(`links that stand alone are 24 px high: ${links}`, async ({ page }) => {
    await page.goto(path);
    const alone = page.locator(links);
    await expect(alone).not.toHaveCount(0);

    const heights = await alone.evaluateAll((all) => all.map((link) => link.getBoundingClientRect().height));

    expect(Math.min(...heights)).toBeGreaterThanOrEqual(24);
  });
}
