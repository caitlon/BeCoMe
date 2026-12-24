import { useEffect, useRef } from "react";
import { useLocation } from "react-router";
import { retryLanguage } from "@/i18n";

/**
 * Asks for the Czech texts again on the next page when their download has failed. Until they
 * arrive the page is English. Nothing happens in any other case.
 */
export function LanguageRetry() {
  const { pathname } = useLocation();
  const triedOn = useRef(pathname);

  useEffect(() => {
    if (triedOn.current === pathname) return;
    triedOn.current = pathname;
    void retryLanguage();
  }, [pathname]);

  return null;
}
