import { useEffect } from "react";

const CHECK_EVERY_MS = 50;

let holds = 0;

/** Takes a hold on a reload and returns what lets go of it. */
function hold(): () => void {
  holds += 1;
  return () => {
    holds -= 1;
  };
}

/**
 * Keeps the app from reloading itself while `active` is true, because a reload would lose
 * something: a text the person has typed, a message they have not read. It is for what stays on
 * screen across a navigation. Whatever belongs to a page is gone once the person has left it.
 */
export function useReloadHold(active: boolean): void {
  useEffect(() => (active ? hold() : undefined), [active]);
}

/**
 * Keeps the app from reloading itself until `work` has settled, and returns it. It is for a
 * request that outlives the page it was sent from and that a reload would cancel at a loss: a
 * photo on its way to the server, a file on its way back.
 */
export function finishBeforeReload<T>(work: Promise<T>): Promise<T> {
  const release = hold();
  work.then(release, release);
  return work;
}

export function isReloadHeld(): boolean {
  return holds > 0;
}

/**
 * Waits until nothing holds a reload, for at most `limit` milliseconds, and says whether that
 * came to pass. It asks twice in a row, because one hold can follow another: a request that has
 * failed lets go a moment before its error message is on screen.
 */
export async function reloadReleased(limit: number): Promise<boolean> {
  const deadline = performance.now() + limit;
  let free = !isReloadHeld();
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, CHECK_EVERY_MS));
    const stillFree = !isReloadHeld();
    if (free && stillFree) return true;
    if (!stillFree && performance.now() >= deadline) return false;
    free = stillFree;
  }
}
