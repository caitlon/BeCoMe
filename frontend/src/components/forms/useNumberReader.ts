import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { toSupportedLanguage } from "@/i18n";
import { readNumber } from "@/lib/readNumber";

/** `readNumber` in the language of the page. */
function useNumberReader() {
  const { i18n } = useTranslation();
  const language = toSupportedLanguage(i18n.language);
  return useCallback((text: string) => readNumber(text, language), [language]);
}

export { useNumberReader };
