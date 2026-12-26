import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router";
import { useTitleReady } from "@/hooks/useDocumentTitle";

export function RouteAnnouncer() {
  const location = useLocation();
  const [announcement, setAnnouncement] = useState("");
  const previousPathname = useRef<string | null>(null);
  const toAnnounce = useRef(false);
  const titleReady = useTitleReady();

  useEffect(() => {
    const previous = previousPathname.current;
    previousPathname.current = location.pathname;

    // A full page load has not navigated anywhere: leave focus on the document so the
    // skip link is still the first Tab stop, and leave the title to the screen reader.
    if (previous === null || previous === location.pathname) return;

    // Scroll to top on navigation
    window.scrollTo(0, 0);

    // Move focus to main content with rAF retry for lazy-loaded routes
    let retries = 0;
    let frameId: number | null = null;
    const focusMain = () => {
      const main = document.getElementById("main-content");
      if (main) {
        if (!main.hasAttribute("tabindex")) {
          main.setAttribute("tabindex", "-1");
        }
        main.focus({ preventScroll: true });
        return;
      }
      /* v8 ignore next 3 */
      if (retries++ < 10) {
        frameId = requestAnimationFrame(focusMain);
      }
    };
    focusMain();

    toAnnounce.current = true;

    return () => {
      if (frameId !== null) cancelAnimationFrame(frameId);
      // Emptied, so that a page whose title was the last one said is heard again.
      setAnnouncement("");
    };
  }, [location.pathname]);

  // Once for each path: a page may go back to loading, and its title is known by then.
  useEffect(() => {
    if (!titleReady || !toAnnounce.current) return;

    // The delay lets the page set its title: its effects run after this one.
    const timeout = setTimeout(() => {
      toAnnounce.current = false;
      setAnnouncement(document.title);
    }, 100);

    return () => clearTimeout(timeout);
  }, [location.pathname, titleReady]);

  return (
    <output
      aria-live="polite"
      aria-atomic="true"
      className="sr-only"
    >
      {announcement}
    </output>
  );
}
