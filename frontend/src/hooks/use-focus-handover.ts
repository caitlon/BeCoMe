import { useLayoutEffect, type RefObject } from "react";

/**
 * For a `main#main-content` that stands in for a page, such as a placeholder or an error panel.
 * If the focus is inside it when the page replaces it, the focused element leaves the DOM and
 * the focus would fall to <body>. It moves to the new main instead, but only when the
 * stand-in held it.
 */
export function useFocusHandover(ref: RefObject<HTMLElement | null>) {
  // A layout effect, because its cleanup runs before the stand-in is removed,
  // while `document.activeElement` still points into it.
  useLayoutEffect(() => {
    const standIn = ref.current;
    // Suspense hides content it has already shown instead of removing it, and runs this
    // cleanup when it does. A hidden stand-in is no target for the skip link, and its
    // id would come ahead of the visible main's, so it gives the id up and takes it back
    // if it is shown again (React does not reapply an id that has not changed).
    standIn?.setAttribute("id", "main-content");
    return () => {
      const hadFocus = standIn?.contains(document.activeElement);
      standIn?.removeAttribute("id");
      if (!hadFocus) return;
      // The replacement is inserted after this cleanup, in the same commit.
      requestAnimationFrame(() => {
        // Focus that has gone somewhere else in the meantime belongs to the user.
        // A stand-in hidden rather than removed keeps it until the next frame.
        const active = document.activeElement;
        if (active !== document.body && !standIn?.contains(active)) return;
        document.getElementById("main-content")?.focus({ preventScroll: true });
      });
    };
  }, [ref]);
}
