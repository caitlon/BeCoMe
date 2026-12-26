import { test, expect, type Request } from '@playwright/test';

import { openProject } from './opinion-page';

/**
 * A decimal comma and a decimal point are read alike, whatever the language of the browser and of the
 * page. Typed by keyboard: a browser reads typed characters unlike a filled value. Nothing needs the API.
 */

const PAGES = [
  { language: 'en', position: 'Position', lower: /^Lower/, peak: /^Peak/, upper: /^Upper/ },
  { language: 'cs', position: 'Pozice', lower: /^Dolní/, peak: /^Vrchol/, upper: /^Horní/ },
] as const;

for (const locale of ['en-US', 'cs-CZ']) {
  test.describe(`Browser in ${locale}`, () => {
    test.use({ locale });

    for (const { language, ...names } of PAGES) {
      test(`page in ${language}: saves what was typed with a comma or a point`, async ({ page }) => {
        const sent: Request[] = [];
        await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
        await openProject(page, { scale: [0, 10], onSave: (request) => sent.push(request) });
        const field = (name: string | RegExp) => page.getByRole('textbox', { name });

        await field(names.position).focus();
        await page.keyboard.type('Director');
        for (const typed of ['2,5', '3.5', '4,25']) {
          await page.keyboard.press('Tab');
          await page.keyboard.type(typed);
        }
        await expect.soft(field(names.lower)).toHaveValue('2,5');
        await expect.soft(field(names.peak)).toHaveValue('3.5');
        await expect.soft(field(names.upper)).toHaveValue('4,25');
        await page.keyboard.press('Enter');

        await expect.poll(() => sent.length).toBe(1);
        expect(sent[0].postDataJSON()).toMatchObject({ lower_bound: 2.5, peak: 3.5, upper_bound: 4.25 });
      });
    }
  });
}
