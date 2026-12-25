/**
 * Shared framer-motion animation presets.
 */

/**
 * Fade-in with upward slide, spread as direct props or passed as `variants`. The transition is part
 * of `animate`, the only place framer-motion reads it from in both cases, so it wins over a
 * `transition` prop beside it.
 */
export const fadeInUp = {
  initial: { opacity: 0, y: 20 },
  animate: { opacity: 1, y: 0, transition: { duration: 0.5 } },
} as const;

/** The same fade, held back by `delay` seconds. */
export const fadeInUpAfter = (delay: number) => ({
  initial: fadeInUp.initial,
  animate: { ...fadeInUp.animate, transition: { ...fadeInUp.animate.transition, delay } },
});

/**
 * The same fade, played once when the element scrolls into view. The delay would hold back a
 * `whileHover` on the same element too, so a card revealed this way lifts with CSS.
 */
export const revealInView = (delay = 0) => ({
  initial: fadeInUp.initial,
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true },
  transition: { ...fadeInUp.animate.transition, delay },
});

/** A parent whose children start their variants `interval` seconds apart. */
export const stagger = (interval: number) => ({
  animate: { transition: { staggerChildren: interval } },
});
