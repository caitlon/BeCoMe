import { useCallback, useEffect, useRef, useState } from "react";
import { scrollBehavior } from "@/hooks/scroll-behavior";

const topInDocument = (element: Element) => element.getBoundingClientRect().top + globalThis.scrollY;

/**
 * Tracks which section is currently visible in the viewport.
 * Returns the ID of the active section and a function that scrolls to a section and focuses its
 * first `h2`.
 *
 * Callers should pass a stable array reference for `sectionIds`
 * (module-level constant or wrapped in useMemo) to avoid re-subscribing on every render.
 */
export function useScrollSpy(sectionIds: readonly string[], defaultId: string) {
  const [activeId, setActiveId] = useState(defaultId);

  useEffect(() => {
    const handleScroll = () => {
      for (const id of sectionIds) {
        const element = document.getElementById(id);
        if (element) {
          const rect = element.getBoundingClientRect();
          if (rect.top <= 150 && rect.bottom >= 150) {
            setActiveId(id);
            break;
          }
        }
      }
    };

    globalThis.addEventListener("scroll", handleScroll);
    handleScroll();
    return () => globalThis.removeEventListener("scroll", handleScroll);
  }, [sectionIds]);

  const ledTo = useRef<{ id: string; top: number } | null>(null);

  const scrollToSection = useCallback((id: string) => {
    const element = document.getElementById(id);
    if (element) {
      const offset = 100;
      const top = topInDocument(element);
      ledTo.current = { id, top };
      globalThis.scrollTo({ top: top - offset, behavior: scrollBehavior() });
      const heading = element.querySelector("h2");
      heading?.setAttribute("tabindex", "-1");
      // A focus that scrolls would cut the smooth scroll short.
      heading?.focus({ preventScroll: true });
    }
  }, []);

  // A section that arrives late moves the ones below it, and with them the heading a press has led to.
  useEffect(() => {
    const led = ledTo.current;
    const element = led && document.getElementById(led.id);
    const heading = element?.querySelector("h2");
    if (!element || document.activeElement !== heading) return;
    if (Math.abs(topInDocument(element) - led.top) > 1) scrollToSection(led.id);
  }, [sectionIds, scrollToSection]);

  return { activeId, scrollToSection } as const;
}
