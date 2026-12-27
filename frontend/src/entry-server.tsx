import { StrictMode, type ReactNode } from "react";
import { prerender } from "react-dom/static";
import { StaticRouter } from "react-router";
import i18n, { i18nReady, type SupportedLanguage } from "@/i18n";
import "@/i18n/english/all";
import { AppWithRouter } from "@/App";
import { ThemeProvider } from "@/components/ThemeProvider";
import { documentTitle } from "@/hooks/useDocumentTitle";
import { publicRouteMeta } from "@/seo/publicRoutes";

export { publicRoutes } from "@/seo/publicRoutes";

/** Switches the renderer to a language. Without its texts the page would be English under a Czech head. */
async function speak(language: SupportedLanguage): Promise<void> {
  // Node's navigator.language follows the LANG of the build machine, so the
  // language detector may have picked Czech. Its texts are awaited first, because their arrival
  // switches the language, and it must not do so in the middle of a render.
  await i18nReady;
  await i18n.changeLanguage(language);
  if (i18n.resolvedLanguage !== language) throw new Error(`The texts of "${language}" did not load`);
}

/**
 * Renders one route to static HTML, the same tree main.tsx mounts with a static
 * router in place of the browser one.
 *
 * The result is the page a signed-out visitor gets in the default theme. No effect runs on the server, so the session probe never starts and
 * the auth context stays in its loading state.
 *
 * @param url - The path to render, for example "/about".
 * @param language - The language of the page.
 * @returns The HTML of the app, to go inside the root element.
 * @throws When React reports any error while rendering, including one inside a
 *   Suspense boundary, which React would otherwise swallow by leaving the
 *   boundary's fallback for the client to replace. A page like that must not ship.
 */
export async function render(url: string, language: SupportedLanguage = "en"): Promise<string> {
  await speak(language);

  const Router = ({ children }: { children: ReactNode }) => (
    <StaticRouter location={url}>{children}</StaticRouter>
  );
  const errors: unknown[] = [];
  const { prelude } = await prerender(
    <StrictMode>
      <ThemeProvider defaultTheme="system" storageKey="become-theme">
        <AppWithRouter Router={Router} />
      </ThemeProvider>
    </StrictMode>,
    {
      onError: (error) => {
        errors.push(error);
      },
    },
  );
  const html = await new Response(prelude).text();
  if (errors.length > 0) {
    const messages = errors.map((error) => (error instanceof Error ? error.message : String(error)));
    throw new Error(`Rendering ${url} failed: ${messages.join("; ")}`);
  }
  return html;
}

interface PageMeta {
  readonly title: string;
  readonly description: string;
  /** The text of the skip link, which stands in index.html beside the app. */
  readonly skipLink: string;
  /** What the preview picture of a shared link says, its og:image:alt. */
  readonly imageAlt: string;
}

/**
 * The texts of one public route: what the page sets as its document title at runtime, what its
 * hero says, and the two texts of index.html that stand outside the app.
 *
 * @param path - One of the paths in `publicRoutes`.
 * @param language - The language of the page.
 * @throws When the path is not a public route.
 */
export async function pageMeta(path: string, language: SupportedLanguage = "en"): Promise<PageMeta> {
  const route = publicRouteMeta.find((candidate) => candidate.path === path);
  if (!route) throw new Error(`No page metadata for ${path}`);
  await speak(language);
  const t = (key: string, name?: string) => i18n.t(key, { name });
  const name = route.titleNameKey ? t(route.titleNameKey) : undefined;
  return {
    title: documentTitle(t(route.titleKey, name), route.titleSuffix),
    description: t(route.descriptionKey),
    skipLink: t("a11y.skipToContent"),
    imageAlt: t("a11y.previewPicture"),
  };
}

/**
 * A path no route matches, rendered into the 404 page. nginx serves that page at every
 * unknown address, so the page cannot belong to one of them.
 */
export const notFoundPath = "/404";

/**
 * The texts of the 404 page, in English: what NotFound sets as its document title at runtime,
 * what it says under the code, and the two texts of index.html that stand outside the app.
 */
export async function notFoundMeta(): Promise<PageMeta> {
  await speak("en");
  return {
    title: documentTitle(i18n.t("pageTitle.notFound")),
    description: i18n.t("notFound.description"),
    skipLink: i18n.t("a11y.skipToContent"),
    imageAlt: i18n.t("a11y.previewPicture"),
  };
}
