import { useEffect, useSyncExternalStore } from "react";

// A non-empty title gets " - BeCoMe" appended unless `suffix` is false;
// an empty title always gives "BeCoMe". The prerender reads the same rule through
// this function, so a page title in the shipped HTML cannot differ from the one
// the page sets.
export function documentTitle(title: string, suffix = true): string {
  if (!title) return "BeCoMe";
  return suffix ? `${title} - BeCoMe` : title;
}

let pagesWaiting = 0;
const listeners = new Set<() => void>();

function countWaiting(change: 1 | -1) {
  pagesWaiting += change;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** False while what is on screen has no title of its own yet. */
export function useTitleReady(): boolean {
  return useSyncExternalStore(subscribe, () => pagesWaiting === 0, () => true);
}

/** For a page, or what stands in for one, while `document.title` is not the title it will have. */
export function useTitleWait(waiting: boolean) {
  useEffect(() => {
    if (!waiting) return;
    countWaiting(1);
    return () => countWaiting(-1);
  }, [waiting]);
}

interface DocumentTitleOptions {
  suffix?: boolean;
  /** False while `title` only stands in for the real one, so that nobody reads it out. */
  ready?: boolean;
}

export function useDocumentTitle(
  title: string,
  { suffix = true, ready = true }: DocumentTitleOptions = {},
) {
  useEffect(() => {
    document.title = documentTitle(title, suffix);
  }, [title, suffix]);

  useTitleWait(!ready);
}
