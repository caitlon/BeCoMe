import { createElement, lazy, type ComponentType, type LazyExoticComponent } from "react";
import { MissingPage } from "@/components/MissingPage";

type PageModule = { readonly default: ComponentType };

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
 * Only pages use this. A chunk that belongs to no navigation must not reload the page, because
 * the person is still on it.
 */
export function lazyPage(load: () => Promise<PageModule>): LazyExoticComponent<ComponentType> {
  return lazy(async () => {
    try {
      const page = await load();
      anyPageLoaded = true;
      return page;
    } catch (error) {
      // The prerender has no document. It renders one route after another in one process, and a
      // page that fails there has to fail the build.
      if (!anyPageLoaded || typeof document === "undefined") throw error;
      return { default: () => createElement(MissingPage, { error }) };
    }
  });
}
