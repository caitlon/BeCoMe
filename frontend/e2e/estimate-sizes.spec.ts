import { test, expect, type Locator, type Page } from '@playwright/test';

import { estimate, openProject, position } from './opinion-page';

/**
 * The sizes of the estimate, in the opinion form and in the tour: the numbers of the two previews
 * can be read, and nothing is cut off or widens a screen of 320px. Nothing needs the API.
 */

/** Smaller letters are not read without zooming. */
const SMALLEST = 10;

/**
 * Fails when a text of the drawing, or a sentence laid over it, is small, leaves it or lies on
 * another text or on a marker.
 */
async function expectReadable(drawing: Locator) {
  const { box, texts, dots } = await drawing.evaluate((svg) => {
    const drawn = [...svg.querySelectorAll('text')].map((text) => {
      const { a, b } = text.getScreenCTM()!;
      return {
        says: text.textContent,
        // The size as written, scaled as the drawing is.
        size: Number.parseFloat(getComputedStyle(text).fontSize) * Math.hypot(a, b),
        box: text.getBoundingClientRect().toJSON() as DOMRect,
      };
    });
    const laidOver = [...svg.parentElement!.querySelectorAll(':scope > p')].map((sentence) => {
      const lines = document.createRange();
      lines.selectNodeContents(sentence);
      return {
        says: sentence.textContent,
        size: Number.parseFloat(getComputedStyle(sentence).fontSize),
        box: lines.getBoundingClientRect().toJSON() as DOMRect,
      };
    });
    // Where the markers come to stand: they grow from nothing as they appear.
    const dots = [...svg.querySelectorAll('circle')].map((circle) => {
      const matrix = (svg as SVGSVGElement).getScreenCTM()!;
      const { x, y } = new DOMPoint(circle.cx.baseVal.value, circle.cy.baseVal.value).matrixTransform(matrix);
      const radius = circle.r.baseVal.value * matrix.a;
      return { left: x - radius, right: x + radius, top: y - radius, bottom: y + radius };
    });
    return { box: svg.getBoundingClientRect().toJSON() as DOMRect, texts: [...drawn, ...laidOver], dots };
  });

  expect(texts.length).toBeGreaterThan(0);
  for (const [index, text] of texts.entries()) {
    expect(text.size, `size of ${text.says}`).toBeGreaterThanOrEqual(SMALLEST);
    expect(text.box.left, `left of ${text.says}`).toBeGreaterThanOrEqual(box.left - 0.5);
    expect(text.box.right, `right of ${text.says}`).toBeLessThanOrEqual(box.right + 0.5);
    expect(text.box.top, `top of ${text.says}`).toBeGreaterThanOrEqual(box.top - 0.5);
    expect(text.box.bottom, `bottom of ${text.says}`).toBeLessThanOrEqual(box.bottom + 0.5);
    for (const dot of dots) {
      const across = Math.min(text.box.right, dot.right) - Math.max(text.box.left, dot.left);
      const down = Math.min(text.box.bottom, dot.bottom) - Math.max(text.box.top, dot.top);
      // A line box holds room above and below its letters, about a third of their size.
      expect(Math.min(across, down), `${text.says} on a marker`).toBeLessThanOrEqual(text.size * 0.3);
    }
    for (const other of texts.slice(index + 1)) {
      const across = Math.min(text.box.right, other.box.right) - Math.max(text.box.left, other.box.left);
      const down = Math.min(text.box.bottom, other.box.bottom) - Math.max(text.box.top, other.box.top);
      // Line boxes reach a little past their letters, so a pixel of them may meet.
      expect(Math.min(across, down), `${text.says} on ${other.says}`).toBeLessThanOrEqual(1);
    }
  }
}

async function openTour(page: Page) {
  await openProject(page);
  await expect(position(page)).toBeVisible();
  await page.goto('/onboarding');
  await page.getByRole('button', { name: 'Get Started' }).click();
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.getByText('Step 3 of 6', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.getByLabel('Lower Bound')).toBeVisible();
}

async function typeInTour(page: Page, [lower, peak, upper]: readonly string[]) {
  await page.getByLabel('Lower Bound').fill(lower);
  await page.getByLabel('Peak').fill(peak);
  await page.getByLabel('Upper Bound').fill(upper);
}

for (const width of [1280, 390, 320]) {
  test.describe(`The previews of an estimate, ${width}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test('the opinion form keeps the three numbers readable and apart', async ({ page }) => {
      await openProject(page, { scale: [-1000, 1234.75] });
      const drawing = page.getByLabel(/Preview of your fuzzy/);

      for (const values of [
        ['500', '500', '500'],
        ['49', '50', '51'],
        ['-1000', '100', '1234.75'],
        ['-1000', '-1000', '-1000'],
        ['1234.75', '1234.75', '1234.75'],
      ]) {
        await estimate(page, 'Lower').fill(values[0]);
        await estimate(page, 'Peak').fill(values[1]);
        await estimate(page, 'Upper').fill(values[2]);
        await expectReadable(drawing);
      }
    });

    test('the tour keeps its numbers and names readable and apart', async ({ page }) => {
      await openTour(page);
      const drawing = page.getByLabel('Triangle preview');

      for (const values of [
        ['30', '50', '70'],
        ['50', '50', '50'],
        ['49', '50', '51'],
        ['0', '50', '100'],
        ['0', '0', '0'],
        ['100', '100', '100'],
        ['33.333333', '50', '66.666667'],
        ['66.666667', '66.666667', '66.666667'],
        // Out of order: the sentence that stands for the triangle.
        ['80', '50', '70'],
      ]) {
        await typeInTour(page, values);
        await expectReadable(drawing);
      }
    });
  });
}

test.describe('The estimate, 320px', () => {
  test.use({ viewport: { width: 320, height: 900 } });

  test('keeps the longer Czech sentence of the tour inside the preview', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('become-language', 'cs'));
    await openProject(page);
    await page.goto('/onboarding');
    await page.getByRole('button', { name: 'Začít' }).click();
    await page.getByRole('button', { name: 'Další' }).click();
    await expect(page.getByText('Krok 3 z 6', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Další' }).click();

    await page.getByLabel('Dolní mez').fill('80');

    await expectReadable(page.getByLabel('Náhled trojúhelníku'));
  });

  test('breaks a long unit instead of widening the opinion form', async ({ page }) => {
    await openProject(page, { unit: 'x'.repeat(50) });
    await expect(position(page)).toBeVisible();
    const card = page.locator('#your-opinion').locator('../..');

    const rightmost = await card.evaluate((element) =>
      Math.max(...[element, ...element.querySelectorAll('*')].map((part) => part.getBoundingClientRect().right)),
    );

    expect(rightmost).toBeLessThanOrEqual(320);
  });
});

for (const width of [1280, 640, 320]) {
  test.describe(`The fields of the tour, ${width}px`, () => {
    // Without the slide of the step, which would move the icon between two measurements.
    test.use({ viewport: { width, height: 900 }, contextOptions: { reducedMotion: 'reduce' } });

    test('show whole numbers, also beside the icon of an error', async ({ page }) => {
      await openTour(page);
      const fields = ['Lower Bound', 'Peak', 'Upper Bound'].map((name) => page.getByRole('textbox', { name }));
      const expectWhole = async () => {
        for (const field of fields) {
          expect(await field.evaluate((input) => input.scrollWidth - input.clientWidth)).toBeLessThanOrEqual(0);
        }
      };

      await typeInTour(page, ['99.5', '100', '99.5']);
      await expectWhole();

      // Off the scale, so that each of the three has its icon once a field is left.
      await typeInTour(page, ['1234.75', '1234.75', '1234.75']);
      await page.keyboard.press('Tab');

      for (const field of fields) {
        await expect(field).toHaveAttribute('aria-invalid', 'true');
        // Polled: with reduced motion a change of style takes one more frame to reach the boxes.
        const spare = () =>
          field.evaluate((input) => {
            const { borderRightWidth, paddingRight } = getComputedStyle(input);
            const textEnd = input.getBoundingClientRect().right - parseFloat(borderRightWidth) - parseFloat(paddingRight);
            return input.nextElementSibling!.querySelector('svg')!.getBoundingClientRect().left - textEnd;
          });
        await expect.poll(spare, 'room between the typed text and the icon').toBeGreaterThanOrEqual(0);
      }
      await expectWhole();
    });
  });
}
