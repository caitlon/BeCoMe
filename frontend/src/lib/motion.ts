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
