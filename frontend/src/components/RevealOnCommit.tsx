import { useLayoutEffect } from "react";

/**
 * Removes the `lang-pending` class from `<html>` once React has committed its first render.
 *
 * The pre-paint script in `index.html` adds the class when the page from the server is not in the
 * reader's language, and `index.css` hides `#root` while it is set. The client entry mounts such a
 * page fresh with `createRoot`, so until React commits, the reader would see the other language. A
 * layout effect runs after the commit and before the browser paints it, so the page appears already
 * in theirs. Removing a class that is not there does nothing.
 */
export function RevealOnCommit({ children }: { readonly children: React.ReactNode }) {
  useLayoutEffect(() => {
    document.documentElement.classList.remove("lang-pending");
  }, []);

  return children;
}
