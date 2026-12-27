import { createElement, lazy, useState, type ComponentType, type FunctionComponent } from "react";
import { MissingPage } from "@/components/MissingPage";
import { isLeaving } from "@/lib/reload-hold";

type PageModule = { readonly default: ComponentType };

/** A page of the router whose chunk can be asked for before the page is rendered. */
export type LazyPage = FunctionComponent & {
  /** Loads the chunk. The page then renders at once, without suspending. A failure is left to the render. */
  readonly preload: () => Promise<void>;
};

let anyPageLoaded = false;

/**
 * `React.lazy` for a page of the router, for the tab that was open before a deploy: its build
 * names chunks the server no longer has, and only a full load brings the new names.
 *
 * A chunk that fails after another page has loaded becomes `MissingPage`, which loads the
 * address in full once the router shows it. A chunk that fails before any page has loaded is
 * thrown to the error boundary: the document is fresh, so another load would ask for the same
 * file. That is also what ends it after one load, with nothing to remember across the load.
 *
 * A chunk that fails while the person is leaving the document becomes `MissingPage` even then,
 * because their navigation is what aborted it. It waits for that navigation and never reloads by
 * itself over it: a document that stays gets the error screen.
 *
 * Only pages use this. A chunk that belongs to no navigation must not reload the page, because
 * the person is still on it.
 */
export function lazyPage(load: () => Promise<PageModule>): LazyPage {
  let preloaded: ComponentType | null = null;

  const Lazy = lazy(async () => {
    try {
      const page = await load();
      anyPageLoaded = true;
      return page;
    } catch (error) {
      // The prerender has no document. It renders one route after another in one process, and a
      // page that fails there has to fail the build.
      if ((!anyPageLoaded && !isLeaving()) || typeof document === "undefined") throw error;
      return { default: () => createElement(MissingPage, { error }) };
    }
  });

  function Page() {
    // Chosen once, so that a chunk that arrives later does not mount the page again.
    const [Shown] = useState<ComponentType>(() => preloaded ?? Lazy);
    return createElement(Shown);
  }

  async function preload() {
    try {
      preloaded = (await load()).default;
      anyPageLoaded = true;
    } catch {
      // The render asks again, and handles a chunk that is gone.
    }
  }

  return Object.assign(Page, { preload });
}
