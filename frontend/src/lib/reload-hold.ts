import { useEffect } from "react";

const CHECK_EVERY_MS = 50;
/** The longest `MissingPage` waits, once for the server and once for the holds, before it reloads. */
export const RELOAD_WAIT_MS = 10_000;
/**
 * How long a navigation is given before the document counts as staying. Longer than all that
 * `MissingPage` waits together (a second before it asks, then both waits above), so that a check
 * begun before the navigation cannot end in a reload over it.
 */
const LEAVING_MS = 2 * RELOAD_WAIT_MS + 5_000;

let holds = 0;
/** Set while the person is on the way out of this document. */
let leaving: ReturnType<typeof setTimeout> | undefined;
/** Whether the last leaving ended with the document back from the back/forward cache. */
let cameBack = false;

/** Takes a hold on a reload and returns what lets go of it. */
function hold(): () => void {
  holds += 1;
  return () => {
    holds -= 1;
  };
}

function stay(): void {
  clearTimeout(leaving);
  leaving = undefined;
}

function leave(): void {
  stay();
  cameBack = false;
  leaving = setTimeout(stay, LEAVING_MS);
}

// A navigation out of the document has begun. It aborts what is still loading, and a reload would
// cancel it. The document can also stay, after a download for one, so this has an end.
if (typeof window !== "undefined") {
  // Safari on iOS never fires `beforeunload`. `navigate` misses the address bar.
  window.addEventListener("beforeunload", leave);
  window.navigation?.addEventListener("navigate", (event) => {
    // A step within the document, as the router takes, and a download both leave it in place.
    if (!event.destination.sameDocument && event.downloadRequest === null) leave();
  });
  // A document that comes back from the back/forward cache is not being left any more. The first
  // `pageshow` of a document says nothing about a navigation that began before it.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    cameBack = true;
    stay();
  });
}

/** Whether the person is on the way out of this document. */
export function isLeaving(): boolean {
  return leaving !== undefined;
}

/**
 * Waits until the person is no longer on the way out of this document, and says whether that is
 * because it came back from the back/forward cache. If not, the time given to the navigation ran
 * out, and a slow one may still be on its way.
 */
export async function leavingEnded(): Promise<boolean> {
  while (isLeaving()) await new Promise((resolve) => setTimeout(resolve, CHECK_EVERY_MS));
  return cameBack;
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
