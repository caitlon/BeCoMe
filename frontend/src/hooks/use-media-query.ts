import * as React from "react";

/**
 * Track whether a CSS media query matches the current viewport.
 *
 * Subscribes to the browser MediaQueryList through useSyncExternalStore and
 * re-renders whenever the match state flips. This lets a component render a
 * single layout for the active breakpoint instead of mounting every variant
 * and hiding the rest with CSS, which would duplicate the DOM and leave hidden
 * form fields owning input refs.
 *
 * Reading through an external store, rather than mirroring the match into
 * useState from an effect, keeps the value correct on the very first render and
 * avoids a synchronous setState inside an effect. Returns false where there is
 * no matchMedia, which includes the server render of the prerendered pages and
 * the first render of their hydration, so a page that depends on the query
 * corrects itself once it is live.
 *
 * @param query - Media query string, for example "(min-width: 1024px)".
 * @returns true while the query matches the viewport.
 */
export function useMediaQuery(query: string): boolean {
  const subscribe = React.useCallback(
    (onStoreChange: () => void) => {
      const mediaQuery = findMediaQueryList(query);
      if (!mediaQuery) return () => {};
      mediaQuery.addEventListener("change", onStoreChange);
      return () => mediaQuery.removeEventListener("change", onStoreChange);
    },
    [query],
  );

  return React.useSyncExternalStore(
    subscribe,
    () => findMediaQueryList(query)?.matches ?? false,
    () => false,
  );
}

/** The live query, or undefined where there is no matchMedia, as on the server. */
export function findMediaQueryList(query: string): MediaQueryList | undefined {
  return typeof globalThis.matchMedia === "function" ? globalThis.matchMedia(query) : undefined;
}
