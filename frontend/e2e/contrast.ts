import { type Locator, type Page } from '@playwright/test';

type ColourProperty = 'color' | 'borderTopColor' | 'fill';

/** Wait until the element and what it lies in have stopped fading, sliding and changing colour. */
export async function settled(target: Locator): Promise<void> {
  await target.evaluate(async (element) => {
    for (let node: Element | null = element; node; node = node.parentElement) {
      await Promise.allSettled(node.getAnimations().map((animation) => animation.finished));
    }
  });
}

/**
 * The WCAG ratio between a computed colour of the element and the surface under it.
 *
 * The surface is every background from the page down to the element (`outside` leaves the element's own out).
 * Alpha and the opacity of the element and its ancestors are blended in, the way the browser paints them.
 */
async function ratio(target: Locator, property: ColourProperty, outside: boolean): Promise<number> {
  return target.evaluate(
    (element, { property, outside }) => {
      type Rgb = [number, number, number];
      const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
      const read = (colour: string): { rgb: Rgb; alpha: number } => {
        canvas.clearRect(0, 0, 1, 1);
        canvas.fillStyle = colour;
        canvas.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data;
        return { rgb: [r, g, b], alpha: a / 255 };
      };
      const over = (top: Rgb, alpha: number, under: Rgb) =>
        top.map((channel, i) => channel * alpha + under[i] * (1 - alpha)) as Rgb;
      const luminance = (rgb: Rgb) => {
        const [r, g, b] = rgb.map((channel) => {
          const c = channel / 255;
          return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };

      const chain: Element[] = [];
      for (let node: Element | null = element; node; node = node.parentElement) chain.unshift(node);
      let surface: Rgb = [255, 255, 255];
      let opacity = 1;
      for (const node of chain) {
        const style = getComputedStyle(node);
        opacity *= Number(style.opacity);
        if (outside && node === element) break;
        const { rgb, alpha } = read(style.backgroundColor);
        surface = over(rgb, alpha * opacity, surface);
      }
      const own = getComputedStyle(element);
      const mark = read(own[property]);
      const [a, b] = [luminance(over(mark.rgb, mark.alpha * opacity, surface)), luminance(surface)];
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    },
    { property, outside },
  );
}

export const contrastWithin = (target: Locator, property: ColourProperty) => ratio(target, property, false);
export const contrastAround = (target: Locator, property: ColourProperty) => ratio(target, property, true);

type Point = { x: number; y: number };

/**
 * The WCAG ratio between two points of the page as painted, for what no computed colour tells: a ring, a shadow,
 * an underline. Points are CSS pixels of the viewport, so the page has to be drawn at a device scale of one.
 */
export async function paintedContrast(page: Page, a: Point, b: Point): Promise<number> {
  const shot = (await page.screenshot()).toString('base64');
  return page.evaluate(
    async ({ shot, a, b }) => {
      const image = new Image();
      image.src = `data:image/png;base64,${shot}`;
      await image.decode();
      const canvas = document.createElement('canvas');
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext('2d')!;
      context.drawImage(image, 0, 0);
      const [bright, dim] = [a, b]
        .map(({ x, y }) => {
          const [r, g, b] = [...context.getImageData(Math.floor(x), Math.floor(y), 1, 1).data].map((channel) => {
            const c = channel / 255;
            return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
          });
          return 0.2126 * r + 0.7152 * g + 0.0722 * b;
        })
        .sort((one, other) => other - one);
      return (bright + 0.05) / (dim + 0.05);
    },
    { shot, a, b },
  );
}

/** The box of a control, whole pixels. */
export async function boxOf(target: Locator) {
  const box = (await target.boundingBox())!;
  return { left: box.x, right: box.x + box.width, top: box.y, bottom: box.y + box.height, midX: box.x + box.width / 2, midY: box.y + box.height / 2 };
}
