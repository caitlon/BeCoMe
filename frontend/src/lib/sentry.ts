import {
  breadcrumbsIntegration,
  captureException,
  init,
  type Breadcrumb,
  type BrowserOptions,
  type ErrorEvent,
  type EventHint,
} from "@sentry/react";
import { knownText, REDACTED, reportText } from "@/lib/error-text";

/**
 * Query parameters that carry a credential and must never reach the error tracker.
 *
 * The password-reset link is the live case: `/reset-password?token=<raw token>` is
 * redeemable until it is used, and both the event's request URL and the navigation
 * breadcrumbs would otherwise carry it verbatim.
 */
const SENSITIVE_PARAMS = ["token", "access_token", "refresh_token"];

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
 * Strip an event of credentials and of what a person or the server wrote.
 *
 * - The text of every error in it, a `cause` included, is rebuilt from known texts.
 * - Sentry looks up the city of the connection's address even when it does not store the address,
 *   unless the event brings a `geo` of its own.
 * - `extra` holds only the SDK's own copies, of an object thrown in place of an error and of the
 *   arguments of a callback that threw. They quote an element with its labels, and no option of
 *   the SDK masks them there.
 */
export function scrubEvent(event: ErrorEvent, hint: EventHint = {}): ErrorEvent {
  for (const error of event.exception?.values ?? []) {
    const message = error.value ?? "";
    error.value = reportText(message, hint.originalException);
    // Chromium writes the message into the stack, and the SDK takes a line of it for a frame when it
    // looks like one. It knows the first line by a name that ends in `Error`. After any other line
    // only the files of this site count as frames.
    const isReadAsStack = message.includes("\n") || !String(error.type).endsWith("Error");
    if (isReadAsStack && error.stacktrace?.frames) {
      error.stacktrace.frames = error.stacktrace.frames.filter(
        ({ filename }) => filename?.startsWith(window.location.origin) && !message.includes(filename),
      );
    }
    // An error that names no file is given the address of the page.
    for (const frame of error.stacktrace?.frames ?? []) {
      if (frame.filename) frame.filename = scrubUrl(frame.filename);
    }
  }
  if (event.message) event.message = knownText(event.message);
  delete event.logentry;
  delete event.extra;

  event.user = { ...event.user, geo: {} };
  if (event.request?.url) {
    event.request.url = scrubUrl(event.request.url);
  }
  return event;
}

/**
 * The attributes of a clicked or typed-in element that a breadcrumb may quote. A label, a title, an
 * alternative text or a field's name is written for the person, and in this app it can hold the name
 * of a member or a project. So what is not on this list is masked, whatever component it comes from.
 */
const QUOTED_ATTRIBUTES = new Set(["id", "class", "type"]);

/** A line of `logger.ts`, whose text is written in the code. */
const APP_LOG_LINE = /^\[(DEBUG|INFO|WARN|ERROR)\] /;

/** What a breadcrumb keeps of the values logged beside such a line. */
const KEPT_LOG_FIELDS = new Set(["status", "requestId"]);

/**
 * Keep the app's own log lines and the class of a logged error.
 *
 * The rest can be anything: a line of another library, an answer of the server, an error whose
 * message quotes what a person wrote.
 */
function scrubConsoleBreadcrumb(breadcrumb: Breadcrumb): Breadcrumb {
  const [logged, context]: unknown[] = breadcrumb.data?.arguments ?? [];
  if (typeof logged !== "string" || !APP_LOG_LINE.test(logged)) {
    const message = logged instanceof Error ? logged.name : REDACTED;
    return { ...breadcrumb, message, data: undefined };
  }

  const kept = Object.entries(context ?? {}).filter(([key]) => KEPT_LOG_FIELDS.has(key));
  return { ...breadcrumb, message: logged, data: Object.fromEntries(kept) };
}

/**
 * Strip credentials and the text of a person from a breadcrumb.
 *
 * Navigation crumbs keep the URLs under `data.from` / `data.to`; fetch and xhr
 * crumbs keep the request URL under `data.url`.
 */
export function scrubBreadcrumb(breadcrumb: Breadcrumb): Breadcrumb {
  if (breadcrumb.category === "console") return scrubConsoleBreadcrumb(breadcrumb);
  // An earlier report: its `event_id` leads to it, so its text is not repeated here.
  if (breadcrumb.category?.startsWith("sentry.")) return { ...breadcrumb, message: undefined };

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
  // The SDK puts it in place of its own integration of the same name.
  integrations: [
    breadcrumbsIntegration({
      dom: { maskAttribute: (name, value) => (QUOTED_ATTRIBUTES.has(name) ? value : REDACTED) },
    }),
  ],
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
