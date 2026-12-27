import { useEffect, useState } from "react";
import { PageLoader } from "@/components/PageLoader";
import { logger } from "@/lib/logger";
import { isLeaving, leavingEnded, RELOAD_WAIT_MS, reloadReleased } from "@/lib/reload-hold";

/**
 * How long nothing is asked of the server. A browser can tell the page nothing of a navigation,
 * and one that is answered within this time has left the document before anything can cancel it.
 */
const FIRST_WAIT_MS = 1_000;

/**
 * Whether a full load of the current address would bring a page. A failed import does not say
 * why it failed, and without a connection the browser would replace the app with its own
 * offline page.
 */
async function serverAnswers(): Promise<boolean> {
  try {
    const response = await fetch(globalThis.location.href, {
      method: "HEAD",
      cache: "no-store",
      // A redirect, to a sign-in in front of the site for one, is an answer too.
      redirect: "manual",
      signal: AbortSignal.timeout(RELOAD_WAIT_MS),
    });
    return response.status < 500;
  } catch {
    return false;
  }
}

async function reloadIsSafe(): Promise<boolean> {
  for (;;) {
    // The holds come second, because a request can start while the server is asked.
    const safe = !isLeaving() && (await serverAnswers()) && (await reloadReleased(RELOAD_WAIT_MS));
    // Nothing is decided while the person is leaving: a navigation fails the request to the
    // server too, and a reload would cancel it.
    if (!isLeaving()) return safe;
    // Nor does the clock bring a reload: only a document back from the cache is asked about again.
    if (!(await leavingEnded())) return false;
  }
}

interface MissingPageProps {
  /** Why the page's chunk did not load. */
  readonly error: unknown;
}

/**
 * Stands in for a page whose chunk did not load and replaces the document with a fresh one
 * from the server. It throws the error to the boundary above instead when the server does not
 * answer or when something still holds the reload (`reload-hold.ts`) after a wait. While the
 * person is leaving the document it does neither, and if the document is still there when the
 * time for that is up, it throws.
 *
 * The reload starts here and not where the import fails, because the router keeps the page a
 * person is leaving on screen until the next one is ready. Once this is mounted they have left
 * it, and if they went somewhere else in the meantime, this never mounts.
 */
export function MissingPage({ error }: MissingPageProps) {
  const [canReload, setCanReload] = useState(true);

  useEffect(() => {
    let shown = true;
    const decide = async () => {
      const safe = await reloadIsSafe();
      if (!shown) return;
      if (safe) {
        logger.warn("A page's chunk is missing, loading the address in full", {
          error: error instanceof Error ? error.message : String(error),
        });
        globalThis.location.reload();
      } else {
        setCanReload(false);
      }
    };
    const wait = setTimeout(() => void decide(), FIRST_WAIT_MS);
    return () => {
      shown = false;
      clearTimeout(wait);
    };
  }, [error]);

  if (!canReload) throw error;
  return <PageLoader />;
}
