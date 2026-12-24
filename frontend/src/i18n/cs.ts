import common from "./locales/cs/common.json";
import landing from "./locales/cs/landing.json";
import auth from "./locales/cs/auth.json";
import about from "./locales/cs/about.json";
import projects from "./locales/cs/projects.json";
import profile from "./locales/cs/profile.json";
import caseStudies from "./locales/cs/caseStudies.json";
import docs from "./locales/cs/docs.json";
import onboarding from "./locales/cs/onboarding.json";
import faq from "./locales/cs/faq.json";
import privacy from "./locales/cs/privacy.json";
import terms from "./locales/cs/terms.json";
import assistant from "./locales/cs/assistant.json";

/** The Czech texts by namespace, in a chunk of their own that only a Czech reader downloads. */
const texts = {
  common,
  landing,
  auth,
  about,
  projects,
  profile,
  caseStudies,
  docs,
  onboarding,
  faq,
  privacy,
  terms,
};

/**
 * The assistant's texts, in a build that has the assistant. Its own chunks bring the English ones
 * (components/assistant/i18n.ts). If they brought the Czech ones too, i18next would take the page for
 * Czech when the texts above did not load.
 */
export const assistantTexts = import.meta.env.VITE_ASSISTANT_ENABLED === "true" ? assistant : null;

export default texts;
