import type { captureException } from "@sentry/react";
import { logger } from "@/lib/logger";

type Hint = Parameters<typeof captureException>[1];

/** More than this many errors before the tracker is there say nothing new. */
const MAX_WAITING = 20;

// Not in the prerender, whose errors fail the build.
const enabled = Boolean(import.meta.env.VITE_SENTRY_DSN) && typeof window !== "undefined";

let send: typeof captureException | null = null;
let loading = false;
const waiting: [error: unknown, hint: Hint][] = [];

/**
 * Sends an error to the error tracker. One that comes before the tracker has loaded waits for it,
 * and makes it load at once. A build without a DSN reports nothing.
 */
export function reportError(error: unknown, hint?: Hint): void {
  if (!enabled) return;
  if (send) {
    send(error, hint);
    return;
  }
  if (waiting.length < MAX_WAITING) waiting.push([error, hint]);
  void startErrorReporting();
}

// What nothing caught, until the tracker listens for it itself. The hints are the tracker's own.
function onError(event: ErrorEvent): void {
  reportError(event.error ?? event.message, {
    mechanism: { handled: false, type: "auto.browser.global_handlers.onerror" },
  });
}

function onUnhandledRejection(event: PromiseRejectionEvent): void {
  reportError(event.reason, {
    mechanism: { handled: false, type: "auto.browser.global_handlers.onunhandledrejection" },
  });
}

if (enabled) {
  window.addEventListener("error", onError);
  window.addEventListener("unhandledrejection", onUnhandledRejection);
}

/**
 * Loads the error tracker, which is a tenth of the app's JavaScript, and hands it the errors that
 * wait. The app calls this once the first page is on screen. When the download fails, the errors
 * keep waiting and the next one tries again.
 */
export async function startErrorReporting(): Promise<void> {
  if (!enabled || send || loading) return;
  loading = true;
  try {
    const { startSentry } = await import("@/lib/sentry");
    send = startSentry();
    window.removeEventListener("error", onError);
    window.removeEventListener("unhandledrejection", onUnhandledRejection);
    for (const [error, hint] of waiting.splice(0)) send(error, hint);
  } catch (error) {
    // Not an error of the app's: an ad blocker refuses this file on every page.
    logger.warn("Error tracker failed to load", { error: error instanceof Error ? error.message : String(error) });
  } finally {
    loading = false;
  }
}
