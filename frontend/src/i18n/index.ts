import i18n, { type BackendModule } from "i18next";
import { initReactI18next } from "react-i18next";
import LanguageDetector from "i18next-browser-languagedetector";
import { reportError } from "@/lib/error-reporting";
import { logger } from "@/lib/logger";

import enCommon from "./locales/en/common.json";

export const defaultNS = "common";

/**
 * The English texts that every page shows. A page brings those of its own (i18n/english), so that
 * they are there together with it and nobody waits for the texts of the other pages.
 */
export const resources = { en: { common: enCommon } } as const;

// The two languages resources exist for, and the only two the backend accepts
// (Literal["en", "cs"] in api/schemas/auth.py and friends).
export type SupportedLanguage = "en" | "cs";

type CzechTexts = typeof import("./cs").default;

const namespaces: (keyof CzechTexts)[] = [
  "common",
  "landing",
  "auth",
  "about",
  "projects",
  "profile",
  "caseStudies",
  "docs",
  "onboarding",
  "faq",
  "privacy",
  "terms",
];

/** The language the server wrote this page in. The app shell and the 404 page say none: they are for everybody. */
function pageLanguage(): string | undefined {
  return typeof document === "undefined" ? undefined : document.documentElement.dataset.pageLanguage;
}

/** After this long a Czech visitor without a Czech page gets an English one instead of waiting on. */
const CZECH_TIMEOUT_MS = 5_000;

let czech: Promise<CzechTexts> | null = null;
let failureReported = false;

async function inTime<T>(download: Promise<T>): Promise<T> {
  // While a Czech page is on the screen the visitor has it all to read, so the app may take as long as it needs.
  if (typeof document !== "undefined" && document.documentElement.lang === "cs") return download;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const tooLate = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error("The Czech texts took too long")), CZECH_TIMEOUT_MS);
  });
  try {
    return await Promise.race([download, tooLate]);
  } finally {
    clearTimeout(timer);
  }
}

async function downloadCzech(): Promise<CzechTexts> {
  try {
    const { default: texts, assistantTexts } = await inTime(import("./cs"));
    if (assistantTexts) i18n.addResourceBundle("cs", "assistant", assistantTexts);
    return texts;
  } catch (error) {
    czech = null;
    if (!failureReported) {
      failureReported = true;
      logger.error("Czech texts failed to load", {
        error: error instanceof Error ? error.message : String(error),
      });
      reportError(error);
    }
    throw error;
  }
}

/** The Czech texts, downloaded once. A download that failed is forgotten, and reported the first time. */
function loadCzech(): Promise<CzechTexts> {
  czech ??= downloadCzech();
  return czech;
}

/** Gives i18next the texts that `resources` lacks: the Czech ones, before it switches to Czech. */
const czechOnDemand: BackendModule = {
  type: "backend",
  init() {},
  read(language, namespace, callback) {
    if (language === "en") {
      // Nothing to wait for: the page that needs these texts brings them.
      callback(null, null);
      return;
    }
    loadCzech().then(
      (texts) => callback(null, texts[namespace as keyof CzechTexts]),
      // `true` marks the failure as one to try again, which the next changeLanguage then does.
      (error: Error) => callback(error, true),
    );
  },
};

const STORAGE_KEY = "become-language";

const detector = new LanguageDetector();
detector.addDetector({ name: "page", lookup: pageLanguage });

/** Settles once the texts of the detected language are there, or could not be loaded. */
export const i18nReady = i18n
  .use(czechOnDemand)
  .use(detector)
  .use(initReactI18next)
  .init({
    fallbackLng: "en",
    defaultNS,
    resources,
    ns: namespaces,
    partialBundledLanguages: true,
    // All at once, since they are one file. i18next reads ten at a time by default, and the rest,
    // read after the first ten had failed, could arrive and leave the page half Czech.
    maxParallelReads: namespaces.length,
    // No try of its own: until the callback is called, a Czech visitor has a page that does not answer, or none.
    maxRetries: 0,
    // "cs-CZ" asks for the texts of "cs" alone.
    load: "languageOnly",
    // Without this, i18n.language can resolve to any code the browser reports,
    // "de-DE" or "fr-CA", and i18next will happily leave it there instead of
    // narrowing to a language resources actually exist for.
    supportedLngs: ["en", "cs"],
    // supportedLngs alone is not enough for a regional tag: i18next first scans
    // the browser's full list of reported languages for an exact match against
    // supportedLngs before it ever tries reducing anything, so a detected list
    // like ["cs-CZ", "en"] matches "en" and drops Czech entirely, never reaching
    // the fallback step that would have reduced "cs-CZ" to "cs". This option makes
    // the exact-match pass itself accept a regional tag whose language part is
    // supported, so "cs-CZ" matches (and its resources load) without waiting for
    // a plainer candidate to win by being listed with no region at all. Verified
    // against the installed i18next 27.0.1 + i18next-browser-languagedetector
    // 8.3.0: even with this on, i18next can still resolve i18n.language itself to
    // the untrimmed regional tag rather than the bare language, so toSupportedLanguage
    // below is what turns whatever it lands on into the exact literal the backend
    // contract requires; this option is what keeps Czech from being discarded
    // before that helper ever runs.
    nonExplicitSupportedLngs: true,
    detection: {
      // What the person chose, then the language the server answered in, so that the app does not
      // change the page they are reading. The browser's list decides where the server did not.
      order: ["localStorage", "page", "navigator"],
      // Nothing is stored for looking at a page: `chooseLanguage` stores a choice.
      caches: [],
      lookupLocalStorage: STORAGE_KEY,
    },
    interpolation: {
      escapeValue: false,
    },
  });

/**
 * Reduce an i18next language tag to the literal the backend accepts.
 *
 * i18n.language can still carry a region ("cs-CZ") or, briefly during startup or
 * for a visitor whose browser reports a third language entirely, something
 * outside {@link SupportedLanguage}. This is the one place that narrows it to
 * "en" or "cs" for every caller that has to send a language to the backend
 * (activation, result export). Keep it explicit rather than trusting init's
 * supportedLngs alone, since only a typed return value makes that contract
 * checkable at the call site.
 *
 * @param language - Usually `i18n.language`.
 * @returns "cs" for any Czech-family tag, "en" otherwise.
 */
export function toSupportedLanguage(language: string): SupportedLanguage {
  return language.startsWith("cs") ? "cs" : "en";
}

/** The language a person asked for and does not have, because its texts did not load. */
let missing: string | null = null;

/**
 * Tells the server which language a person has chosen, so that it sends their next page in it (nginx.conf).
 * The server cannot see `localStorage`. The cookie goes to this host alone and ends with the browser
 * session: the rules on cookies ask for no consent to one that remembers a language only so long.
 */
function tellServer(language: SupportedLanguage): void {
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `become_language=${language}; Path=/; SameSite=Lax${secure}`;
}

/** Switches the page to the language that a person picks, and keeps the choice for their next visit. */
export async function chooseLanguage(language: SupportedLanguage): Promise<void> {
  try {
    localStorage.setItem(STORAGE_KEY, language);
  } catch {
    // Storage blocked or full: the cookie below still tells the server.
  }
  tellServer(language);
  await i18n.changeLanguage(language);
}

/** Asks again for the texts that did not load. The page changes to that language once they arrive. */
export async function retryLanguage(): Promise<void> {
  if (missing) await i18n.changeLanguage(missing);
}

/**
 * Has the browser fetch the texts of a language that a person is about to choose. i18next does not
 * hear of it, so the page stays as it is, and a failure is left to the switch to find.
 */
export function prepareLanguage(language: SupportedLanguage): void {
  if (language === "cs") import("./cs").catch(() => {});
}

/**
 * Keep the parts of the page that live outside React in the interface language.
 *
 * Sets the HTML lang attribute for screen readers and the text of the skip link,
 * which sits in index.html so that it exists before React mounts.
 */
function applyDocumentLanguage(lng: string) {
  document.documentElement.lang = lng;
  const skipLink = document.querySelector(".skip-to-content");
  if (skipLink) {
    skipLink.textContent = i18n.t("a11y.skipToContent");
  }
}

i18n.on("languageChanged", (lng) => {
  // i18next takes the new language even when its texts did not load. The page is English then, so
  // its dates, its `lang` and what it tells the backend have to be English too. The choice stays
  // stored, for the next try and the next visit.
  missing = toSupportedLanguage(lng) === i18n.resolvedLanguage ? null : lng;
  if (missing) i18n.language = "en";
  /* v8 ignore next */
  if (typeof document !== "undefined") {
    applyDocumentLanguage(i18n.language);
  }
});
// Only what `localStorage` holds from an earlier session can differ from the page, and the server does not know
// of it yet.
const written = pageLanguage();
if (written && toSupportedLanguage(i18n.language) !== written) tellServer(toSupportedLanguage(i18n.language));

// While the texts of the language are on their way, the page stays as the server wrote it.
/* v8 ignore next */
if (typeof document !== "undefined" && toSupportedLanguage(i18n.language) === i18n.resolvedLanguage) {
  applyDocumentLanguage(i18n.resolvedLanguage);
}

export default i18n;
