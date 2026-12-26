import { useRef, type ComponentProps } from "react";
import type { Content } from "@radix-ui/react-dialog";

type ContentProps = ComponentProps<typeof Content>;
type AutoFocusHandlers = Pick<ContentProps, "onOpenAutoFocus" | "onCloseAutoFocus">;

// Safari gives no focus to a button that is clicked or tapped, so the last pressed control is kept.
let lastPressed: Element | null = null;
if (typeof document !== "undefined") {
  document.addEventListener(
    "click",
    ({ target }) => {
      lastPressed = target instanceof Element ? target.closest('button, a[href], [role="menuitem"]') : null;
    },
    { capture: true },
  );
}

/** The control that opens what is about to take the focus. */
export function findOpener(): HTMLElement | null {
  const focused = document.activeElement;
  const opener = lastPressed && focused?.contains(lastPressed) ? lastPressed : focused;
  if (!(opener instanceof HTMLElement) || opener === document.body) return null;

  const menu = opener.closest('[role="menu"]');
  if (!menu) return opener;
  // A menu row is gone by the time the dialog closes; the menu is labelled by its trigger.
  return document.getElementById(menu.getAttribute("aria-labelledby") ?? "");
}

function hasNoFocus(): boolean {
  return !document.activeElement || document.activeElement === document.body;
}

/**
 * The auto-focus handlers for a Radix dialog `Content`, so that closing the dialog
 * gives the focus back to what opened it. Without a trigger Radix has nothing to
 * hand it to.
 */
export function useReturnFocus({ onOpenAutoFocus, onCloseAutoFocus }: AutoFocusHandlers) {
  const openerRef = useRef<HTMLElement | null>(null);

  return {
    onOpenAutoFocus: (event: Event) => {
      openerRef.current = findOpener();
      onOpenAutoFocus?.(event);
    },
    onCloseAutoFocus: (event: Event) => {
      onCloseAutoFocus?.(event);
      if (event.defaultPrevented || !hasNoFocus()) return;

      openerRef.current?.focus({ preventScroll: true });
      // The opener may be gone, disabled or never known.
      if (hasNoFocus()) document.getElementById("main-content")?.focus({ preventScroll: true });
    },
  };
}
