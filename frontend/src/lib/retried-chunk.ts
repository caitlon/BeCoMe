import { startTransition, useEffect, useState } from "react";
import { reportError } from "@/lib/error-reporting";
import { logger } from "@/lib/logger";

/**
 * Makes a hook that hands out a lazy chunk that is no page: `null` until it has loaded, and after
 * a failure too. A failed import is forgotten, so it is tried again on the next mount and
 * whenever `attempt` changes, which `React.lazy` never does. Nothing is thrown, and a failure
 * leaves the page alone. Whether a new try asks the server again is up to the browser: WebKit keeps
 * the failure of a module that the chunk itself imports.
 *
 * The attempts that fail in a row are reported once. A chunk that a deploy has removed fails on
 * every page, and that is one event, not one for each navigation.
 *
 * @param name - What did not load, for the log.
 * @param load - The `import()` of the chunk.
 */
export function retriedChunk<T extends object>(
  name: string,
  load: () => Promise<T>,
): (attempt?: string) => T | null {
  let loaded: T | null = null;
  let loading: Promise<T> | null = null;
  let reported = false;

  function start(): Promise<T> {
    loading ??= load().then(
      (chunk) => {
        loaded = chunk;
        return chunk;
      },
      (error: unknown) => {
        loading = null;
        if (!reported) {
          reported = true;
          logger.error(`${name} failed to load`, {
            error: error instanceof Error ? error.message : String(error),
          });
          reportError(error);
        }
        throw error;
      },
    );
    return loading;
  }

  return function useRetriedChunk(attempt) {
    // Seeded from what has already loaded, so a later mount shows it on its first render.
    const [chunk, setChunk] = useState<T | null>(loaded);

    useEffect(() => {
      let active = true;
      start().then(
        (next) => {
          // A transition, so that it cannot make React drop server HTML that is still hydrating.
          if (active) startTransition(() => setChunk(next));
        },
        () => {},
      );
      return () => {
        active = false;
      };
    }, [attempt]);

    return chunk;
  };
}
