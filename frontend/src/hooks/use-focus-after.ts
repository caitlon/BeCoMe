import { useRef } from "react";

/**
 * For a dialog whose success can take away what opened it: `focusAfter` names where the focus
 * goes instead. `aim` asks for that element, `drop` forgets it.
 */
export function useFocusAfter(focusAfter?: () => HTMLElement | null) {
  const target = useRef<HTMLElement | null>(null);

  return {
    aim: () => {
      target.current = focusAfter?.() ?? null;
    },
    drop: () => {
      target.current = null;
    },
    onCloseAutoFocus: () => {
      target.current?.focus();
      // The next close of the same dialog may be a cancel.
      target.current = null;
    },
  };
}
