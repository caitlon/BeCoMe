import { type Locator, type Page } from '@playwright/test';

type ColourProperty = 'color' | 'backgroundColor' | 'borderTopColor' | 'fill' | 'stroke';

/** Wait until the element and what it lies in have stopped fading, sliding and changing colour. */
export async function settled(target: Locator): Promise<void> {
  await target.evaluate(async (element) => {
    for (let node: Element | null = element; node; node = node.parentElement) {
      await Promise.allSettled(node.getAnimations().map((animation) => animation.finished));
    }
  });
}

type Rgb = [number, number, number];

/** The WCAG 2 contrast ratio of two opaque colours. */
function wcagRatio(a: Rgb, b: Rgb): number {
  const luminance = (rgb: Rgb) => {
    const [red, green, blue] = rgb.map((channel) => {
      const c = channel / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
  };
  const [bright, dim] = [luminance(a), luminance(b)].sort((one, other) => other - one);
  return (bright + 0.05) / (dim + 0.05);
}

/**
 * The WCAG ratio between a computed colour of the element and the surface under it.
 *
 * The surface is every background from the page down to the element (`outside` leaves the element's own out).
 * Alpha, the opacity of the element and its ancestors, and the fill or stroke opacity of a shape are blended in,
 * the way the browser paints them.
 */
async function ratio(target: Locator, property: ColourProperty, outside: boolean): Promise<number> {
  const [mark, surface] = await target.evaluate(
    (element, { property, outside }): [Rgb, Rgb] => {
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
      const style = getComputedStyle(element);
      const { rgb, alpha } = read(style[property]);
      if (property === 'fill') opacity *= Number(style.fillOpacity);
      if (property === 'stroke') opacity *= Number(style.strokeOpacity);
      return [over(rgb, alpha * opacity, surface), surface];
    },
    { property, outside },
  );
  return wcagRatio(mark, surface);
}

export const contrastWithin = (target: Locator, property: ColourProperty) => ratio(target, property, false);
export const contrastAround = (target: Locator, property: ColourProperty) => ratio(target, property, true);

type Point = { x: number; y: number };

/**
 * The WCAG ratio between two points of the page as painted, for what no computed colour tells: a ring, a shadow,
 * an underline. The points are CSS pixels of the viewport.
 */
export const paintedContrast = (page: Page, a: Point, b: Point) => bestPaintedContrast(page, [a], b);

/** The best of those ratios for the given points, for a mark with gaps: a dashed line, the letters of a word. */
export async function bestPaintedContrast(page: Page, points: Point[], beside: Point): Promise<number> {
  const shot = (await page.screenshot({ scale: 'css' })).toString('base64');
  const [other, ...marks] = await page.evaluate(
    async ({ shot, points }) => {
      const image = new Image();
      image.src = `data:image/png;base64,${shot}`;
      await image.decode();
      const canvas = document.createElement('canvas');
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext('2d')!;
      context.drawImage(image, 0, 0);
      return points.map(({ x, y }) => [...context.getImageData(Math.floor(x), Math.floor(y), 1, 1).data].slice(0, 3) as Rgb);
    },
    { shot, points: [beside, ...points] },
  );
  return Math.max(...marks.map((mark) => wcagRatio(mark, other)));
}

/** The edges and the middle of a control in the viewport, on the whole pixels the browser paints it at. */
export async function boxOf(target: Locator) {
  const { x, y, width, height } = (await target.boundingBox())!;
  return { left: Math.round(x), top: Math.round(y), bottom: Math.round(y + height), midX: x + width / 2, midY: y + height / 2 };
}
