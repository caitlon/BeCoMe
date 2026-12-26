/**
 * The behavior for a scroll asked for in JavaScript, which the CSS rule for less motion does not
 * reach. Ask at the moment of the scroll: the setting can change while the page is open.
 */
export function scrollBehavior(): ScrollBehavior {
  return typeof globalThis.matchMedia === "function"
    && globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches
    ? "auto"
    : "smooth";
}
