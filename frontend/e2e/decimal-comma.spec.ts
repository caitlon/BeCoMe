import { test, expect, type Request } from '@playwright/test';

import { openSignedIn } from './form-helpers';
import { openProject } from './opinion-page';

/**
 * A decimal comma and a decimal point are read alike, whatever the language of the browser and of the
 * page. Typed by keyboard: a browser reads typed characters unlike a filled value. Nothing needs the API.
 */

const PAGES = [
  {
    language: 'en',
    position: 'Position', lower: /^Lowest/, peak: /^Best guess/, upper: /^Highest/,
    newProject: 'New Project', projectName: 'Project Name', fourthStep: 'Go to step 4', preview: 'Triangle preview',
  },
  {
    language: 'cs',
    position: 'Pozice', lower: /^Nejnižší/, peak: /^Nejlepší odhad/, upper: /^Nejvyšší/,
    newProject: 'Nový projekt', projectName: 'Název projektu', fourthStep: 'Přejít na krok 4', preview: 'Náhled trojúhelníku',
  },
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
        for (const typed of ['2,5', '4,25', '3.5']) {
          await page.keyboard.press('Tab');
          await page.keyboard.type(typed);
        }
        await expect.soft(field(names.lower)).toHaveValue('2,5');
        await expect.soft(field(names.upper)).toHaveValue('4,25');
        await expect.soft(field(names.peak)).toHaveValue('3.5');
        await page.keyboard.press('Enter');

        await expect.poll(() => sent.length).toBe(1);
        expect(sent[0].postDataJSON()).toMatchObject({ lower_bound: 2.5, peak: 3.5, upper_bound: 4.25 });
      });

      test(`page in ${language}: creates a project with the scale that was typed`, async ({ page }) => {
        const sent: Request[] = [];
        await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
        await openSignedIn(page, '/projects');
        await page.route('**/api/v1/projects', (route) => {
          sent.push(route.request());
          return route.fulfill({ status: 201, json: { id: 'p1' } });
        });
        const field = (name: string) => page.getByRole('textbox', { name, exact: true });
        async function retype(name: string, text: string) {
          await field(name).focus();
          await page.keyboard.press('ControlOrMeta+a');
          await page.keyboard.type(text);
        }

        await page.getByRole('button', { name: names.newProject }).click();
        await expect(page.getByRole('textbox', { name: names.projectName })).toBeFocused();
        await page.keyboard.type('Flood prevention');
        await retype('Minimum', '-2,5');
        await retype('Maximum', '7.5');
        await expect.soft(field('Minimum')).toHaveValue('-2,5');
        await expect.soft(field('Maximum')).toHaveValue('7.5');
        await page.keyboard.press('Enter');

        await expect.poll(() => sent.length).toBe(1);
        expect(sent[0].postDataJSON()).toMatchObject({ scale_min: -2.5, scale_max: 7.5 });
      });

      test(`page in ${language}: the tour draws what was typed with a comma`, async ({ page }) => {
        await page.addInitScript((value) => localStorage.setItem('become-language', value), language);
        await openSignedIn(page, '/onboarding');
        await page.getByRole('button', { name: names.fourthStep }).click();
        const lower = page.getByLabel(names.lower);

        await lower.focus();
        await page.keyboard.press('ControlOrMeta+a');
        await page.keyboard.type('2,5');

        await expect.soft(lower).toHaveValue('2,5');
        await expect(page.getByLabel(names.preview).getByText('2.5', { exact: true })).toBeVisible();
      });
    }
  });
}
