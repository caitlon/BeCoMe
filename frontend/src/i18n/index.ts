import i18n, { type BackendModule } from "i18next";
import { initReactI18next } from "react-i18next";
import LanguageDetector from "i18next-browser-languagedetector";
import * as Sentry from "@sentry/react";
import { logger } from "@/lib/logger";

import enCommon from "./locales/en/common.json";
import enLanding from "./locales/en/landing.json";
import enAuth from "./locales/en/auth.json";
import enAbout from "./locales/en/about.json";
import enProjects from "./locales/en/projects.json";
import enProfile from "./locales/en/profile.json";
import enCaseStudies from "./locales/en/caseStudies.json";
import enDocs from "./locales/en/docs.json";
import enOnboarding from "./locales/en/onboarding.json";
import enFaq from "./locales/en/faq.json";
import enPrivacy from "./locales/en/privacy.json";
import enTerms from "./locales/en/terms.json";

export const defaultNS = "common";

/** English comes with the app: it is what the prerendered pages show and the fallback of every key. */
export const resources = {
  en: {
    common: enCommon,
    landing: enLanding,
    auth: enAuth,
    about: enAbout,
    projects: enProjects,
    profile: enProfile,
    caseStudies: enCaseStudies,
    docs: enDocs,
    onboarding: enOnboarding,
    faq: enFaq,
    privacy: enPrivacy,
    terms: enTerms,
  },
} as const;

const namespaces = Object.keys(resources.en);

// The two languages resources exist for, and the only two the backend accepts
// (Literal["en", "cs"] in api/schemas/auth.py and friends).
export type SupportedLanguage = "en" | "cs";

type CzechTexts = typeof import("./cs").default;

/** After this long a Czech visitor gets the English page instead of waiting on. */
const CZECH_TIMEOUT_MS = 5_000;

let czech: Promise<CzechTexts> | null = null;
let failureReported = false;

async function downloadCzech(): Promise<CzechTexts> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const tooLate = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error("The Czech texts took too long")), CZECH_TIMEOUT_MS);
  });
  try {
    const { default: texts, assistantTexts } = await Promise.race([import("./cs"), tooLate]);
    if (assistantTexts) i18n.addResourceBundle("cs", "assistant", assistantTexts);
    return texts;
  } catch (error) {
    czech = null;
    if (!failureReported) {
      failureReported = true;
      logger.error("Czech texts failed to load", {
        error: error instanceof Error ? error.message : String(error),
      });
      Sentry.captureException(error);
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

/** The Czech texts, downloaded once. A download that failed is forgotten, and reported the first time. */
function loadCzech(): Promise<CzechTexts> {
  czech ??= downloadCzech();
  return czech;
}

/** Gives i18next the texts that `resources` lacks: it asks before it switches to Czech, never for English. */
const czechOnDemand: BackendModule = {
  type: "backend",
  init() {},
  read(_language, namespace, callback) {
    loadCzech().then(
      (texts) => callback(null, texts[namespace as keyof CzechTexts]),
      // `true` marks the failure as one to try again, which the next changeLanguage then does.
      (error: Error) => callback(error, true),
    );
  },
};

/** Settles once the texts of the detected language are there, or could not be loaded. */
export const i18nReady = i18n
  .use(czechOnDemand)
  .use(LanguageDetector)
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
    // No try of its own: until the callback is called, a Czech visitor sees an empty page.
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
      order: ["localStorage", "navigator"],
      caches: ["localStorage"],
      lookupLocalStorage: "become-language",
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
/* v8 ignore next */
if (typeof document !== "undefined") {
  applyDocumentLanguage(i18n.resolvedLanguage ?? "en");
}

export default i18n;
