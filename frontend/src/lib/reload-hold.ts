import { useEffect } from "react";

let holds = 0;
const running = new Set<Promise<unknown>>();
let lastFailureAt = -Infinity;

/** How long a toast stays on screen, which is where a failed request is reported. */
const FAILURE_SHOWN_MS = 5_000;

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

/**
 * Keeps the app from reloading itself until `work` has settled, and returns it. It is for a
 * request that outlives the page it was sent from and that a reload would cancel at a loss: a
 * photo on its way to the server, a file on its way back.
 */
export function finishBeforeReload<T>(work: Promise<T>): Promise<T> {
  running.add(work);
  work.then(
    () => running.delete(work),
    () => {
      lastFailureAt = performance.now();
      running.delete(work);
    },
  );
  return work;
}

/** Resolves once no work given to `finishBeforeReload` is running. */
export async function runningWorkSettled(): Promise<void> {
  while (running.size > 0) {
    await Promise.allSettled(running);
    // A new task, so that whoever waited for the result has used it, saved the file for one.
    await new Promise((resolve) => setTimeout(resolve));
  }
}

/**
 * Whether work given to `finishBeforeReload` failed a moment ago. The message about it is still
 * on screen then, and a reload would wipe it before the person has read it.
 */
export function workJustFailed(): boolean {
  return performance.now() - lastFailureAt < FAILURE_SHOWN_MS;
}

export function isReloadHeld(): boolean {
  return holds > 0 || running.size > 0;
}
