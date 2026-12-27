import { useRef } from "react";

import { PageSpinner } from "@/components/PageSpinner";
import { useFocusHandover } from "@/hooks/use-focus-handover";
import { useTitleWait } from "@/hooks/useDocumentTitle";

/**
 * The placeholder shown while a route or the session check loads. It is a
 * `main#main-content` so the skip link has a target from the first render,
 * and it hands the focus on to the page that replaces it.
 */
export function PageLoader() {
  const ref = useRef<HTMLElement>(null);
  useFocusHandover(ref);
  useTitleWait(true);

  return (
    <main
      ref={ref}
      id="main-content"
      tabIndex={-1}
      className="min-h-screen flex items-center justify-center"
    >
      <PageSpinner />
    </main>
  );
}
