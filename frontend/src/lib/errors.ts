/**
 * Typed error taxonomy for API requests.
 *
 * Every error the ApiClient can throw is one of the classes below, so callers
 * can branch on the failure category, with `instanceof` or a predicate from the
 * end of this file, without inspecting HTTP status codes directly.
 *
 * A status is not always enough. `POST /auth/login` answers 403 both for an
 * unverified account and for a refused bot check, and those need different
 * screens. The API distinguishes them with a `code` field in the error body
 * (api/middleware/exception_handlers.py::ERROR_CODES), which every error below
 * carries through unchanged. Branch on that, never on the `detail` sentence: the
 * sentence is a server-side constant written for a human, and rewording it must
 * not change what the app does.
 */

/**
 * The code the API sends for every way the Turnstile bot check can refuse a
 * request, an absent token included. One value on purpose: it says which screen
 * to draw without telling a caller what the check saw.
 */
export const TURNSTILE_REFUSED_CODE = 'turnstile_refused';

/**
 * The code the API sends when a password change is given a wrong current password.
 * It rides on a 400, not a 401, so the request is not mistaken for a lost session.
 */
export const CURRENT_PASSWORD_INCORRECT_CODE = 'current_password_incorrect'; // pragma: allowlist secret

/**
 * The API refused a mutation because the CSRF token it carried is missing or does
 * not belong to the current session. Usually another tab signed in again, so this
 * tab still holds the token of the session that tab replaced.
 */
export const CSRF_INVALID_CODE = 'csrf_invalid';

/** Only a browser that says so is offline: one that says it is online may still reach nothing. */
export const isBrowserOffline = (): boolean => navigator.onLine === false;

/** A fetch() call itself failed: offline, DNS failure, CORS, aborted, etc. */
export class NetworkError extends Error {
  readonly cause?: unknown;
  /** As it was at the failure, so that the message does not change when the connection returns. */
  readonly offline = isBrowserOffline();

  constructor(message = 'Network request failed', options?: { cause?: unknown }) {
    super(message);
    this.name = 'NetworkError';
    this.cause = options?.cause;
  }
}

/** The request failed while the browser said that it was offline. */
export const isOfflineFailure = (error: unknown): boolean => error instanceof NetworkError && error.offline;

/**
 * A streamed response ended before it said it was finished: the body closed with
 * no terminal event, so whatever was received is a truncated answer.
 */
export class StreamIncompleteError extends Error {
  constructor(message = 'The stream ended before it completed') {
    super(message);
    this.name = 'StreamIncompleteError';
  }
}

/**
 * A form's request was not sent because the Turnstile widget handed it no token:
 * "late" when the check was still running after the wait, "failed" when the widget
 * reported an error or could not be drawn.
 */
export class TurnstileUnfinishedError extends Error {
  constructor(public readonly reason: 'late' | 'failed') {
    super(`No Turnstile token: ${reason}`);
    this.name = 'TurnstileUnfinishedError';
  }
}

/**
 * Base class for any non-2xx HTTP response. Kept as the general fallback.
 *
 * `code` is the API's machine-readable name for this answer, present only on the
 * errors that have one. Undefined means the response carried no code, which is
 * also what an API deployed before the field existed answers, so a caller
 * reading it must treat "absent" as the behaviour it had before.
 */
export class HttpError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly code?: string
  ) {
    super(message);
    this.name = 'HttpError';
  }
}

export class UnauthorizedError extends HttpError {
  constructor(message = 'Unauthorized', code?: string) {
    super(message, 401, code);
  }
}

export class ForbiddenError extends HttpError {
  constructor(message = 'Forbidden', code?: string) {
    super(message, 403, code);
  }
}

export class RateLimitError extends HttpError {
  constructor(
    message = 'Too many requests',
    public readonly retryAfter?: number,
    code?: string
  ) {
    super(message, 429, code);
  }
}

export class ServerError extends HttpError {
  constructor(
    message = 'Server error',
    status = 500,
    code?: string,
    public readonly retryAfter?: number
  ) {
    super(message, status, code);
  }
}

// A plain boolean, not a type predicate: the class has the shape of HttpError, so after a
// predicate that said no TypeScript would take an HttpError for `never`.
export const isUnauthorized = (error: unknown): boolean =>
  error instanceof UnauthorizedError;

export const isRateLimited = (error: unknown): error is RateLimitError =>
  error instanceof RateLimitError;

/**
 * The bot check refused this request, whatever the reason.
 *
 * The one 403 that must never be read as "your account is unverified": the check
 * is fail-closed, so while Cloudflare's siteverify is unreachable every sign-in
 * is refused, and telling those users to confirm an address they confirmed long
 * ago sends them into a resend flow that is guarded too.
 */
export const isTurnstileRefusal = (error: unknown): boolean =>
  error instanceof HttpError && error.code === TURNSTILE_REFUSED_CODE;

/** The current password typed into the change-password form was wrong. */
export const isCurrentPasswordIncorrect = (error: unknown): boolean =>
  error instanceof HttpError && error.code === CURRENT_PASSWORD_INCORRECT_CODE;

/** A network hiccup or a 5xx: the service itself is the problem, not the request. */
export const isServiceUnavailable = (error: unknown): boolean =>
  error instanceof NetworkError || error instanceof ServerError;

/**
 * A silent refresh that failed without saying the session is over: the service is down
 * (isServiceUnavailable) or the refresh route's per-IP limit answered 429. Neither is an
 * expiry, so neither may sign the user out. A separate name, because describeError reads
 * isServiceUnavailable first and would hide a 429's retry-after line behind it.
 */
export const isRefreshUnavailable = (error: unknown): boolean =>
  isServiceUnavailable(error) || isRateLimited(error);
