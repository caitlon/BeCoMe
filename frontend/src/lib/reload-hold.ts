import { useEffect } from "react";

let holds = 0;
const running = new Set<Promise<unknown>>();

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
  const settled = () => {
    running.delete(work);
  };
  work.then(settled, settled);
  return work;
}

/**
 * Waits until no work given to `finishBeforeReload` is running.
 *
 * @returns Whether all of it succeeded. The person has yet to read about a failure, and a reload
 *   would wipe the message.
 */
export async function runningWorkSucceeded(): Promise<boolean> {
  let succeeded = true;
  while (running.size > 0) {
    const results = await Promise.allSettled(running);
    succeeded &&= results.every((result) => result.status === "fulfilled");
    // A new task, so that whoever waited for the result has used it, saved the file for one.
    await new Promise((resolve) => setTimeout(resolve));
  }
  return succeeded;
}

export function isReloadHeld(): boolean {
  return holds > 0 || running.size > 0;
}
