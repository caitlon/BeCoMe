import { useLayoutEffect, useRef, useState } from "react";

/**
 * The width of an element in CSS pixels, kept up to date while the element is on the page.
 *
 * A chart drawn at this width keeps its text at the size it is written in: an SVG that scales with the card
 * shrinks its labels to half their size on a phone.
 */
export function useElementWidth<T extends HTMLElement>(initial: number) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(initial);

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setWidth((last) => Math.round(element.clientWidth) || last);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return [ref, width] as const;
}
