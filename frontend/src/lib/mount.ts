import type { ReactNode } from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import * as Sentry from "@sentry/react";
import type { SupportedLanguage } from "@/i18n";
import { setHydrating, setOverServerPage, shouldHydrate } from "@/lib/hydration";
import { logger } from "@/lib/logger";

/**
 * Mounts the app into the root element: hydrates the prerendered HTML for an
 * English visitor on the route it was rendered for and renders a fresh tree
 * otherwise (see shouldHydrate).
 *
 * A fresh tree empties the root first. When the visitor can read a page there (the English one that a
 * Czech visitor sees after a long wait, the 404 page), the page that takes its place is loaded before
 * that, so the two change places in one frame and no loader comes between them. However long that
 * takes, the visitor has a page to read, whose links work.
 *
 * The hydrating flag is set before hydrateRoot because ThemeProvider, which starts from
 * what the server rendered, and the assistant's mount in App.tsx read it once, at mount.
 */
export async function mountApp(
  rootElement: HTMLElement,
  tree: ReactNode,
  language: SupportedLanguage,
  preloadPage: (pathname: string) => Promise<void>,
): Promise<void> {
  if (shouldHydrate(rootElement, language, window.location.pathname)) {
    setHydrating(true);
    hydrateRoot(rootElement, tree, {
      // A callback makes Sentry record the error as handled. Without one, a recoverable
      // hydration error (a browser extension or a page translator changing the DOM)
      // is recorded as unhandled, and React's default console report is lost.
      onRecoverableError: Sentry.reactErrorHandler((error) => {
        logger.error("Recoverable hydration error", {
          error: error instanceof Error ? error.message : String(error),
        });
      }),
    });
  } else {
    const overServerPage = rootElement.childElementCount > 0;
    if (overServerPage && getComputedStyle(rootElement).visibility !== "hidden") {
      await preloadPage(window.location.pathname);
    }
    setOverServerPage(overServerPage);
    createRoot(rootElement).render(tree);
  }
}
