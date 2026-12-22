import { useEffect, useState } from "react";
import { PageLoader } from "@/components/PageLoader";
import { logger } from "@/lib/logger";
import { failedWorkCount, isReloadHeld, runningWorkSettled } from "@/lib/reload-hold";

const TIMEOUT_MS = 10_000;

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
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return response.status < 500;
  } catch {
    return false;
  }
}

/** Waits for the running requests, but not longer than for the server. */
async function requestsSettled(): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, TIMEOUT_MS);
  });
  await Promise.race([runningWorkSettled(), timeout]);
  clearTimeout(timer);
}

async function reloadIsSafe(): Promise<boolean> {
  const failedBefore = failedWorkCount();
  if (!(await serverAnswers())) return false;
  // After the server's answer, because a request can start while it is out.
  await requestsSettled();
  // The person has yet to read about a request that failed, and a reload would wipe the message.
  return !isReloadHeld() && failedWorkCount() === failedBefore;
}

interface MissingPageProps {
  /** Why the page's chunk did not load. */
  readonly error: unknown;
}

/**
 * Stands in for a page whose chunk did not load and replaces the document with a fresh one
 * from the server. It throws the error to the boundary above instead when the server does not
 * answer or when a reload would lose unfinished work (`reload-hold.ts`).
 *
 * The reload starts here and not where the import fails, because the router keeps the page a
 * person is leaving on screen until the next one is ready. Once this is mounted they have left
 * it, and if they went somewhere else in the meantime, this never mounts.
 */
export function MissingPage({ error }: MissingPageProps) {
  const [canReload, setCanReload] = useState(true);

  useEffect(() => {
    let shown = true;
    void reloadIsSafe().then((safe) => {
      if (!shown) return;
      if (safe) {
        logger.warn("A page's chunk is missing, loading the address in full", {
          error: error instanceof Error ? error.message : String(error),
        });
        globalThis.location.reload();
      } else {
        setCanReload(false);
      }
    });
    return () => {
      shown = false;
    };
  }, [error]);

  if (!canReload) throw error;
  return <PageLoader />;
}
