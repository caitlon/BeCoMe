/**
 * Typed error taxonomy for API requests.
 *
 * Every error the ApiClient can throw is one of the classes below, each
 * carrying a `kind` discriminant so callers can branch on the failure
 * category without inspecting HTTP status codes directly.
 *
 * A status is not always discriminant enough. `POST /auth/login` answers 403
 * both for an unverified account and for a refused bot check, and those need
 * different screens. The API distinguishes them with a `code` field in the
 * error body (api/middleware/exception_handlers.py::ERROR_CODES), which every
 * error below carries through unchanged. Branch on that, never on the `detail`
 * sentence: the sentence is a server-side constant written for a human, and
 * rewording it must not change what the app does.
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

/** The invitation names an email that no account uses. */
export const INVITEE_NOT_FOUND_CODE = 'invitee_not_found';

/** The invitee already has a pending invitation to this project. */
export const ALREADY_INVITED_CODE = 'already_invited';

/** The invitee is already a member of this project. */
export const ALREADY_MEMBER_CODE = 'already_member';

/** The shared example project does not take invitations. */
export const EXAMPLE_PROJECT_NOT_INVITABLE_CODE = 'example_project_not_invitable';

/** The project admin tried to leave the project; ownership has to be transferred first. */
export const ADMIN_CANNOT_LEAVE_CODE = 'admin_cannot_leave';

/** The invitation being accepted, declined or revoked by the project admin no longer exists. */
export const INVITATION_NOT_FOUND_CODE = 'invitation_not_found';

/** The uploaded photo is not a JPEG, PNG, GIF or WebP file. */
export const PHOTO_TYPE_NOT_ALLOWED_CODE = 'photo_type_not_allowed';

/** The uploaded photo is over the size limit. */
export const PHOTO_TOO_LARGE_CODE = 'photo_too_large';

/** The uploaded photo's content does not match the type it declared. */
export const PHOTO_CONTENT_MISMATCH_CODE = 'photo_content_mismatch';

/** The uploaded photo could not be decoded as an image. */
export const PHOTO_UNREADABLE_CODE = 'photo_unreadable';

/** The uploaded photo has more pixels than the API accepts. */
export const PHOTO_DIMENSIONS_TOO_LARGE_CODE = 'photo_dimensions_too_large';

/**
 * The API refused a mutation because the CSRF token it carried is missing or does
 * not belong to the current session. Usually another tab signed in again, so this
 * tab still holds the token of the session that tab replaced.
 */
export const CSRF_INVALID_CODE = 'csrf_invalid';

/** The sign-in was refused: the email or the password is wrong, and the API does not say which. */
export const INVALID_CREDENTIALS_CODE = 'invalid_credentials';

/** The sign-up email is on a disposable-address list. */
export const DISPOSABLE_EMAIL_DOMAIN_CODE = 'disposable_email_domain';

/** The sign-up email's domain has no mail servers, usually a typo. */
export const UNRESOLVABLE_EMAIL_DOMAIN_CODE = 'unresolvable_email_domain';

/** An opinion value lies outside the project's scale. */
export const VALUES_OUT_OF_RANGE_CODE = 'values_out_of_range';

/** A scale change would leave an existing opinion outside the new range. */
export const SCALE_EXCLUDES_OPINIONS_CODE = 'scale_excludes_opinions';

/** A scale change gave a minimum that is not below the maximum. */
export const SCALE_RANGE_INVALID_CODE = 'scale_range_invalid';

/** Account deletion named a new admin who cannot take the project over. */
export const INVALID_PROJECT_DISPOSITION_CODE = 'invalid_project_disposition';

/** Account deletion did not cover exactly the projects the user still administers. */
export const ACCOUNT_HAS_OWNED_PROJECTS_CODE = 'account_has_owned_projects';

/** A fetch() call itself failed: offline, DNS failure, CORS, aborted, etc. */
export class NetworkError extends Error {
  readonly kind = 'network' as const;
  readonly cause?: unknown;

  constructor(message = 'Network request failed', options?: { cause?: unknown }) {
    super(message);
    this.name = 'NetworkError';
    this.cause = options?.cause;
  }
}

/**
 * A streamed response ended before it said it was finished: the body closed with
 * no terminal event, so whatever was received is a truncated answer.
 */
export class StreamIncompleteError extends Error {
  readonly kind = 'streamIncomplete' as const;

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
  readonly kind = 'turnstileUnfinished' as const;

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
  readonly kind: 'client' | 'unauthorized' | 'forbidden' | 'rateLimited' | 'server' = 'client';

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
  override readonly kind = 'unauthorized' as const;

  constructor(message = 'Unauthorized', code?: string) {
    super(message, 401, code);
  }
}

export class ForbiddenError extends HttpError {
  override readonly kind = 'forbidden' as const;

  constructor(message = 'Forbidden', code?: string) {
    super(message, 403, code);
  }
}

export class RateLimitError extends HttpError {
  override readonly kind = 'rateLimited' as const;

  constructor(
    message = 'Too many requests',
    public readonly retryAfter?: number,
    code?: string
  ) {
    super(message, 429, code);
  }
}

export class ServerError extends HttpError {
  override readonly kind = 'server' as const;

  constructor(message = 'Server error', status = 500, code?: string) {
    super(message, status, code);
  }
}

export const isNetworkError = (error: unknown): error is NetworkError =>
  error instanceof NetworkError;

export const isUnauthorized = (error: unknown): error is UnauthorizedError =>
  error instanceof UnauthorizedError;

export const isRateLimited = (error: unknown): error is RateLimitError =>
  error instanceof RateLimitError;

export const isServerError = (error: unknown): error is ServerError =>
  error instanceof ServerError;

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
  isNetworkError(error) || isServerError(error);

/**
 * A silent refresh that failed without saying the session is over: the service is down
 * (isServiceUnavailable) or the refresh route's per-IP limit answered 429. Neither is an
 * expiry, so neither may sign the user out. A separate name, because describeError reads
 * isServiceUnavailable first and would hide a 429's retry-after line behind it.
 */
export const isRefreshUnavailable = (error: unknown): boolean =>
  isServiceUnavailable(error) || isRateLimited(error);

/**
 * Worth retrying automatically: transient network/server failures only.
 *
 * Same predicate as isServiceUnavailable today, kept as a separate name on
 * purpose: "should react-query retry this" and "should the UI show a
 * service-unavailable message" are distinct decisions that may diverge later.
 */
export const isRetryable = (error: unknown): boolean =>
  isNetworkError(error) || isServerError(error);
