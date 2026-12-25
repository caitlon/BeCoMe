import type { ReactNode } from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import type { SupportedLanguage } from "@/i18n";
import { keepOnlyServerClicks } from "@/lib/early-click";
import { reportError } from "@/lib/error-reporting";
import { setHydrating, setOverServerPage, shouldHydrate } from "@/lib/hydration";
import { logger } from "@/lib/logger";

/**
 * Mounts the app into the root element: hydrates the prerendered HTML when it is
 * in the visitor's language and for this route, and renders a fresh tree
 * otherwise (see shouldHydrate).
 *
 * A fresh tree empties the root first. When the visitor can read a page there (a Czech one whose texts
 * did not load for the app, the 404 page), the page that takes its place is loaded before
 * that, so the two change places in one frame and no loader comes between them. However long that
 * takes, the visitor has a page to read, whose links work.
 *
 * The hydrating flag is set before hydrateRoot because ThemeProvider, which starts from
 * what the server rendered, reads it once, at mount.
 */
export async function mountApp(
  rootElement: HTMLElement,
  tree: ReactNode,
  language: SupportedLanguage,
  preloadPage: (pathname: string) => Promise<void>,
): Promise<void> {
  const overServerPage = rootElement.childElementCount > 0;
  setOverServerPage(overServerPage);
  keepOnlyServerClicks(rootElement);
  if (shouldHydrate(rootElement, language, window.location.pathname)) {
    setHydrating(true);
    hydrateRoot(rootElement, tree, {
      // React has already recovered (a browser extension or a page translator changed the DOM),
      // so this goes out as a handled error, and replaces React's own console report.
      onRecoverableError: (error, { componentStack }) => {
        logger.error("Recoverable hydration error", {
          error: error instanceof Error ? error.message : String(error),
        });
        reportError(error, { contexts: { react: { componentStack } } });
      },
    });
  } else {
    if (overServerPage && getComputedStyle(rootElement).visibility !== "hidden") {
      await preloadPage(window.location.pathname);
    }
    createRoot(rootElement).render(tree);
  }
}
