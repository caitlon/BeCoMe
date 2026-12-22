import { useEffect } from "react";

let holds = 0;

/**
 * Keeps the app from reloading itself while `active` is true, because a reload would lose
 * something the person has not finished. It is for what stays on screen across a navigation:
 * whatever belongs to a page is gone once the person has left that page.
 */
export function useReloadHold(active: boolean): void {
  useEffect(() => {
    if (!active) return;
    holds += 1;
    return () => {
      holds -= 1;
    };
  }, [active]);
}

export function isReloadHeld(): boolean {
  return holds > 0;
}
