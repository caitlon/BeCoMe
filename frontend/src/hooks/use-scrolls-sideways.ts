import { useEffect, useRef, useState } from "react";

// The browser rounds the two widths on its own, so a content that fits can come out a pixel wider.
const ROUNDING = 1;

/** Whether an element scrolls sideways, its only child being wider, or did when it took the focus it still has. */
export function useScrollsSideways<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [scrolls, setScrolls] = useState(false);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    // Focused, it stays as it is when it stops scrolling: without its Tab stop the focus would fall to the page.
    const measure = () =>
      setScrolls(element.scrollWidth > element.clientWidth + ROUNDING || document.activeElement === element);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    element.addEventListener("blur", measure);
    return () => {
      observer.disconnect();
      element.removeEventListener("blur", measure);
    };
  }, []);

  return [ref, scrolls] as const;
}
