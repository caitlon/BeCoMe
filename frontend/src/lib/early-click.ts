/**
 * A click on a button of a prerendered page before React holds that page. The script in index.html
 * keeps the last one, because the page can be read a second or two before its code is there.
 */
interface EarlyClick {
  button: HTMLButtonElement | null;
  /** The buttons that wait for the app; until this is set, all of them do. */
  among?: ReadonlySet<Element>;
  readonly hold: (event: Event) => void;
}

declare global {
  interface Window {
    earlyClick?: EarlyClick;
  }
}

/**
 * Before React renders: from now on only a click on a button of the server's HTML is kept. The ones
 * that React draws itself, such as the reload button of the error screen, answer at once.
 */
export function keepOnlyServerClicks(rootElement: HTMLElement): void {
  if (window.earlyClick) window.earlyClick.among = new Set(rootElement.querySelectorAll("button"));
}

/** Once React holds the page: makes the kept click again, and lets every later one through. */
export function repeatEarlyClick(): void {
  const early = window.earlyClick;
  if (!early) return;
  delete window.earlyClick;
  removeEventListener("click", early.hold, true);

  const { button, among } = early;
  if (!button) return;
  if (button.isConnected) {
    button.click();
    return;
  }
  // React has drawn the page anew: the 404 page, or the page of a reader of another language. The names of
  // its buttons may have changed with the theme, so the place tells which one it was. A different number of
  // them is a different page.
  const now = document.querySelectorAll<HTMLButtonElement>("#root button");
  const before = [...(among ?? [])];
  const redrawn = now.length === before.length ? now[before.indexOf(button)] : undefined;
  // The language button may offer the other language by now, because the page already has the wanted one.
  if (redrawn?.dataset.language === button.dataset.language) redrawn?.click();
}
