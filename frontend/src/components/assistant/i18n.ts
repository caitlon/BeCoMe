import i18n from "@/i18n";
import enAssistant from "@/i18n/locales/en/assistant.json";

/**
 * Registers the English texts of the assistant namespace at runtime, outside the
 * static `resources` map in i18n/index.ts, so a build without the feature carries
 * none of its copy. The Czech ones come with the other Czech texts (i18n/cs.ts).
 * All of the feature's lazy chunks (AssistantRoot.tsx for the panel,
 * triggers.tsx for the buttons, AssistantPrivacyCard.tsx for the profile card)
 * import this module; in a build they share one i18n chunk that is evaluated
 * once. The `hasResourceBundle` guard makes a repeat call a no-op, which is
 * what tests, which import the module many times, need. The cost is in dev HMR:
 * an edited assistant.json is not re-applied until a full reload.
 */
export function registerAssistantI18n(): void {
  if (!i18n.hasResourceBundle("en", "assistant")) {
    i18n.addResourceBundle("en", "assistant", enAssistant);
  }
}

registerAssistantI18n();
