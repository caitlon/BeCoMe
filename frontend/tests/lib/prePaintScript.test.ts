import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { runInlineScript } from "@tests/support/inline-script";

interface Browser {
  readonly theme?: string | null;
  readonly language?: string | null;
  /** The language the server wrote the page in, when it is one of its pages. */
  readonly page?: "en" | "cs";
  readonly darkOs?: boolean;
  readonly navigatorLanguages?: readonly string[];
  readonly navigatorLanguage?: string;
  readonly noLanguagesList?: boolean;
  readonly noMatchMedia?: boolean;
  readonly storageThrows?: boolean;
}

function run({
  theme = null,
  language = null,
  page,
  darkOs = false,
  navigatorLanguages = ["en-US"],
  navigatorLanguage = navigatorLanguages[0],
  noLanguagesList = false,
  noMatchMedia = false,
  storageThrows = false,
}: Browser): string[] {
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => {
      if (storageThrows) throw new DOMException("denied", "SecurityError");
      if (key === "become-theme") return theme;
      if (key === "become-language") return language;
      return null;
    },
  });
  vi.stubGlobal(
    "matchMedia",
    noMatchMedia
      ? undefined
      : (query: string) => ({ matches: query === "(prefers-color-scheme: dark)" && darkOs }),
  );
  vi.stubGlobal("navigator", {
    languages: noLanguagesList ? undefined : navigatorLanguages,
    language: navigatorLanguage,
  });

  if (page) document.documentElement.dataset.pageLanguage = page;
  runInlineScript();

  return [...document.documentElement.classList];
}

// The same lists as browsers send them in Accept-Language, which nginx reads (scripts/ci/check-prerender.sh).
const readers: { header: string; languages: string[]; page: "en" | "cs" }[] = JSON.parse(
  readFileSync(resolve(__dirname, "../../../tests/shared/reader_languages.json"), "utf-8"),
);

describe("pre-paint script in index.html", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.documentElement.className = "";
    delete document.documentElement.dataset.czechTexts;
    delete document.documentElement.dataset.pageLanguage;
    document.head.innerHTML = "";
  });

  const preloads = () =>
    [...document.head.querySelectorAll("link[rel=modulepreload]")].map((link) => link.getAttribute("href"));

  it("starts the download of the Czech texts for a Czech visitor", () => {
    document.documentElement.dataset.czechTexts = "/assets/cs-1.js";

    run({ language: "cs" });

    expect(preloads()).toEqual(["/assets/cs-1.js"]);
  });

  it("downloads no Czech texts for an English visitor", () => {
    document.documentElement.dataset.czechTexts = "/assets/cs-1.js";

    run({ language: "en" });

    expect(preloads()).toEqual([]);
  });

  // What decides is the earlier choice, then the page, then the browser's list.
  it.each([
    { page: "cs", stored: null, browser: ["cs-CZ"], hidden: false, texts: true },
    { page: "cs", stored: null, browser: ["en-US"], hidden: false, texts: true },
    { page: "cs", stored: "cs", browser: ["en-US"], hidden: false, texts: true },
    { page: "cs", stored: "en", browser: ["cs-CZ"], hidden: true, texts: false },
    { page: "en", stored: null, browser: ["en-US"], hidden: false, texts: false },
    { page: "en", stored: null, browser: ["cs-CZ"], hidden: false, texts: false },
    { page: "en", stored: "en", browser: ["cs-CZ"], hidden: false, texts: false },
    { page: "en", stored: "cs", browser: ["en-US"], hidden: true, texts: true },
  ] as const)(
    "on a page in $page, with $stored stored and $browser: hidden $hidden, Czech texts $texts",
    ({ page, stored, browser, hidden, texts }) => {
      document.documentElement.dataset.czechTexts = "/assets/cs-1.js";

      const classes = run({ page, language: stored, navigatorLanguages: browser });

      expect(classes.includes("lang-pending")).toBe(hidden);
      expect(preloads()).toEqual(texts ? ["/assets/cs-1.js"] : []);
    },
  );

  it("asks for nothing on a page without the address, as the dev server's is", () => {
    expect(run({ language: "cs" })).toContain("lang-pending");
    expect(preloads()).toEqual([]);
  });

  it("uses a stored dark theme", () => {
    expect(run({ theme: "dark" })).toContain("dark");
  });

  it("prefers a stored light theme over a dark OS", () => {
    const classes = run({ theme: "light", darkOs: true });

    expect(classes).toContain("light");
    expect(classes).not.toContain("dark");
  });

  it("follows a dark OS when nothing is stored", () => {
    expect(run({ darkOs: true })).toContain("dark");
  });

  it("follows a light OS when the stored choice is system", () => {
    expect(run({ theme: "system", darkOs: false })).toContain("light");
  });

  it("treats an unknown stored theme as system", () => {
    expect(run({ theme: "purple", darkOs: true })).toContain("dark");
  });

  it("falls back to light when matchMedia is missing and nothing is stored", () => {
    const classes = run({ noMatchMedia: true });

    expect(classes).toContain("light");
    expect(classes).not.toContain("dark");
  });

  it("marks a stored regional Czech language as pending", () => {
    expect(run({ language: "cs-CZ" })).toContain("lang-pending");
  });

  it("does not mark stored regional English even when the browser prefers Czech", () => {
    expect(run({ language: "en-US", navigatorLanguages: ["cs"] })).not.toContain("lang-pending");
  });

  it("falls back to navigator.language when navigator.languages is missing", () => {
    const classes = run({ noLanguagesList: true, navigatorLanguage: "cs-CZ" });

    expect(classes).toContain("lang-pending");
  });

  it("marks a stored Czech language as pending", () => {
    expect(run({ language: "cs" })).toContain("lang-pending");
  });

  it("does not mark stored English even when the browser reports Czech", () => {
    expect(run({ language: "en", navigatorLanguages: ["cs-CZ"] })).not.toContain("lang-pending");
  });

  it("takes the first supported browser language, skipping unsupported ones", () => {
    expect(run({ navigatorLanguages: ["de-DE", "cs-CZ", "en"] })).toContain("lang-pending");
  });

  it("does not mark a browser list that reaches English first", () => {
    expect(run({ navigatorLanguages: ["en-US", "cs"] })).not.toContain("lang-pending");
  });

  it.each(readers)("agrees with the server on the list $header", ({ languages, page }) => {
    expect(run({ navigatorLanguages: languages }).includes("lang-pending")).toBe(page === "cs");
  });

  it("does not mark a browser with no supported language", () => {
    expect(run({ navigatorLanguages: ["de-DE"] })).not.toContain("lang-pending");
  });

  it("still sets a theme and a language when storage throws", () => {
    const classes = run({ storageThrows: true, darkOs: true, navigatorLanguages: ["cs"] });

    expect(classes).toContain("dark");
    expect(classes).toContain("lang-pending");
  });
});
