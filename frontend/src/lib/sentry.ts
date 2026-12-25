import { captureException, init, type Breadcrumb, type BrowserOptions, type ErrorEvent } from "@sentry/react";

/**
 * Query parameters that carry a credential and must never reach the error tracker.
 *
 * The password-reset link is the live case: `/reset-password?token=<raw token>` is
 * redeemable until it is used, and both the event's request URL and the navigation
 * breadcrumbs would otherwise carry it verbatim.
 */
const SENSITIVE_PARAMS = ["token", "access_token", "refresh_token"];

const REDACTED = "[redacted]";

/**
 * Replace the value of every credential-bearing query parameter in a URL.
 *
 * Relative URLs are preserved as relative; anything unparseable is returned as-is,
 * since a scrubber must never be the reason an event fails to send.
 */
export function scrubUrl(raw: string): string {
  let parsed: URL;
  try {
    // Base only so relative URLs parse; nothing is ever requested from it. The
    // .invalid TLD is reserved and can never resolve.
    parsed = new URL(raw, "https://placeholder.invalid");
  } catch {
    return raw;
  }

  const present = SENSITIVE_PARAMS.filter((name) => parsed.searchParams.has(name));
  if (present.length === 0) return raw;

  for (const name of present) {
    parsed.searchParams.set(name, REDACTED);
  }

  const isAbsolute = /^[a-z][a-z0-9+.-]*:/i.test(raw);
  return isAbsolute ? parsed.toString() : `${parsed.pathname}${parsed.search}${parsed.hash}`;
}

/**
 * Strip credentials from the URL an event reports, and stop the lookup of the sender's city.
 *
 * Sentry looks up the city of the connection's address even when it does not store the
 * address, unless the event brings a `geo` of its own.
 */
export function scrubEvent(event: ErrorEvent): ErrorEvent {
  event.user = { ...event.user, geo: {} };
  if (event.request?.url) {
    event.request.url = scrubUrl(event.request.url);
  }
  return event;
}

/**
 * Strip credentials from a breadcrumb.
 *
 * Navigation crumbs keep the URLs under `data.from` / `data.to`; fetch and xhr
 * crumbs keep the request URL under `data.url`.
 */
export function scrubBreadcrumb(breadcrumb: Breadcrumb): Breadcrumb {
  const data = breadcrumb.data;
  if (!data) return breadcrumb;

  for (const key of ["from", "to", "url"]) {
    const value = data[key];
    if (typeof value === "string") {
      data[key] = scrubUrl(value);
    }
  }
  return breadcrumb;
}

/**
 * What the browser SDK collects, and how an event is cleaned before it leaves.
 *
 * Unless `userInfo` is off, the SDK asks Sentry to store the sender's IP address with
 * every error event, session record, and span.
 */
export const reportingOptions = {
  dataCollection: { userInfo: false },
  beforeSend: scrubEvent,
  beforeBreadcrumb: scrubBreadcrumb,
} satisfies BrowserOptions;

/**
 * Starts the SDK and returns what sends an error with it. Only `error-reporting.ts` imports this
 * module, and lazily, so that the SDK stays out of what a page waits for.
 */
export function startSentry(): typeof captureException {
  init({
    dsn: import.meta.env.VITE_SENTRY_DSN,
    environment: import.meta.env.VITE_APP_ENV ?? (import.meta.env.DEV ? "development" : "production"),
    tracesSampleRate: 0.1,
    ...reportingOptions,
  });
  return captureException;
}
