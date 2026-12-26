import { findMediaQueryList } from "@/hooks/use-media-query";

/**
 * The behavior for a scroll asked for in JavaScript, which the CSS rule for less motion does not
 * reach. Ask at the moment of the scroll: the setting can change while the page is open.
 */
export function scrollBehavior(): ScrollBehavior {
  return findMediaQueryList("(prefers-reduced-motion: reduce)")?.matches ? "auto" : "smooth";
}
