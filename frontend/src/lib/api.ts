import {
  User,
  AuthResponse,
  Project,
  ProjectWithRole,
  ProjectListItem,
  Opinion,
  CalculationResult,
  Invitation,
  Member,
  ProjectInvitation,
  SentInvitation,
  ProjectDisposition,
  CreateProjectInput,
  UpdateProjectInput,
  CreateOpinionInput,
  RegisterInput,
  UpdateUserInput,
  ChangePasswordInput,
  ApiError,
} from '@/types/api';
import type { SupportedLanguage } from '@/i18n';
import { logger } from '@/lib/logger';
import { withRefreshLock } from '@/lib/refresh-lock';
import { finishBeforeReload } from '@/lib/reload-hold';
import {
  HttpError,
  NetworkError,
  UnauthorizedError,
  ForbiddenError,
  RateLimitError,
  ServerError,
  isUnauthorized,
  isRefreshUnavailable,
} from '@/lib/errors';

export { HttpError } from '@/lib/errors';

const API_BASE_URL = import.meta.env.VITE_API_URL || '/api/v1';

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

const CSRF_HEADER = 'X-CSRF-Token';

/**
 * Carries a Cloudflare Turnstile token on the four endpoints open to anonymous
 * callers. The API reads the same name (api/human_check.py) and answers 403
 * when the token is missing, spent, or minted for another form.
 */
const TURNSTILE_HEADER = 'X-Turnstile-Token';

/**
 * The Turnstile header for a call that has a token, and nothing for one that has
 * none. A build with no sitekey mints no tokens, so the header is simply absent
 * and the request looks exactly as it did before the check existed.
 */
function turnstileHeaders(token?: string | null): Record<string, string> {
  return token ? { [TURNSTILE_HEADER]: token } : {};
}

/**
 * Carries the interface language on the calls that send an email. The API
 * reads it as the standard Accept-Language header (api/dependencies.py) rather than
 * a body field: the request models reject unknown fields, and the SPA and the API
 * deploy separately, so a new field would fail with 422 against an API that has not
 * redeployed yet, while an old API simply ignores the header.
 */
const LANGUAGE_HEADER = 'Accept-Language';

/** The Accept-Language header for a call whose email follows the interface language. */
function languageHeaders(language: SupportedLanguage): Record<string, string> {
  return { [LANGUAGE_HEADER]: language };
}

/**
 * Reads the __Host-csrf_token cookie, which only works when the API answers on
 * this app's own origin, meaning local development, where Vite proxies /api/v1. On the
 * deploys the cookie belongs to the API host and document.cookie shows nothing,
 * which is why the token also arrives as a response header.
 *
 * The __Host- prefix is enforced by the browser, not by us: it only accepts the
 * cookie from this exact host, over HTTPS, with Path=/ and no Domain. That is what
 * stops a page on a sibling subdomain from writing a session cookie of its own.
 */
function readCsrfCookie(): string | null {
  const match = /(?:^|; )__Host-csrf_token=([^;]*)/.exec(document.cookie);
  return match ? decodeURIComponent(match[1]) : null;
}

/**
 * Reads an error response body once, returning the human-facing `detail` and the
 * machine-readable `code` beside it.
 *
 * `detail` matches FastAPI's error shape: either a plain string, or a validation
 * array whose first entry's `msg` is shown. An unparseable body (not JSON at all)
 * gets the generic fallback text, since nothing about the failure is known at
 * that point. A body that parses fine but simply omits `detail` returns an empty
 * string instead, so callers building a typed error can fall back to that error
 * class's own, more specific default message.
 *
 * `code` is undefined unless the body carries one as a string. That covers both
 * the errors the API sends no code for and an API deployed before the field
 * existed, and the two are indistinguishable here on purpose: a caller has to
 * treat an absent code as the behaviour it had before codes.
 *
 * One read, not two: a Response body can only be consumed once.
 */
async function parseErrorBody(response: Response): Promise<{ detail: string; code?: string }> {
  const error: ApiError | undefined = await response.json().catch(() => undefined);

  if (error === undefined) {
    return { detail: 'An unexpected error occurred' };
  }

  const code = typeof error.code === 'string' ? error.code : undefined;

  if (typeof error.detail === 'string') {
    return { detail: error.detail, code };
  }
  if (Array.isArray(error.detail)) {
    return { detail: error.detail[0]?.msg || 'Validation error', code };
  }
  return { detail: '', code };
}

/**
 * Reads a Retry-After header as whole seconds. The header is either a count of seconds
 * or an HTTP-date; a date becomes the seconds left until it (0 once it has passed), and
 * anything else is undefined rather than NaN, which would be stored as null.
 */
function parseRetryAfter(header: string | null): number | undefined {
  const value = header?.trim();
  if (!value) return undefined;
  if (/^\d+$/.test(value)) return Number(value);
  // Date.parse also reads '1.5' or '-5' as a date; an HTTP-date always has a month name.
  if (!/[a-z]/i.test(value)) return undefined;
  const date = Date.parse(value);
  return Number.isNaN(date) ? undefined : Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

/** Classifies a non-ok response into the typed error taxonomy. */
export async function toHttpError(response: Response): Promise<HttpError> {
  const { detail, code } = await parseErrorBody(response);
  const message = detail || undefined;

  if (response.status === 401) {
    return new UnauthorizedError(message, code);
  }
  if (response.status === 403) {
    return new ForbiddenError(message, code);
  }
  if (response.status === 429) {
    return new RateLimitError(message, parseRetryAfter(response.headers.get('Retry-After')), code);
  }
  if (response.status >= 500) {
    const retryAfter = parseRetryAfter(response.headers.get('Retry-After'));
    return new ServerError(message, response.status, code, retryAfter);
  }
  return new HttpError(detail || 'An unexpected error occurred', response.status, code);
}

/** Wraps fetch() so a network-level failure (offline, DNS, CORS) surfaces as a NetworkError. */
export async function safeFetch(input: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : 'Network request failed';
    throw new NetworkError(message, { cause });
  }
}

class ApiClient {
  private refreshInFlight: Promise<void> | null = null;
  private sessionExpiredNotified = false;
  private onSessionExpired: (() => void) | null = null;
  /**
   * The CSRF token as last handed back by the API, in an X-CSRF-Token response
   * header on login, refresh, and the session probe. On every deployed
   * environment this is the only copy the app can reach: the cookie holding the
   * same value belongs to the API host, not to this one.
   */
  private csrfToken: string | null = null;
  /**
   * Counts the sign-ins and sign-outs this tab knows of. A request belongs to the count it was
   * sent under. Once the count has moved on, its answer speaks for a session this tab no longer
   * has: the CSRF token and the expiry signal stay as they are, and a 401 is not retried,
   * because the retry would go out with the cookies of the next account.
   */
  private sessionEpoch = 0;

  /** Registers the callback fired when a session cannot be recovered by a silent refresh. */
  setOnSessionExpired(fn: (() => void) | null): void {
    this.sessionExpiredNotified = false;
    this.onSessionExpired = fn;
  }

  /**
   * Marks everything sent so far as the business of an earlier session. The client calls it for
   * a sign-in and a sign-out of its own, AuthContext for one it hears of from another tab.
   *
   * The CSRF token stays until the new session's own arrives: a write in between is then refused
   * as a mismatch, and never takes the new account's token from the cookie.
   */
  sessionChanged(): void {
    this.sessionEpoch += 1;
    this.refreshInFlight = null;
  }

  /**
   * Picks up the CSRF token from a response that carries one, unless its request was sent under
   * an earlier session.
   */
  private captureCsrfToken(response: Response, epoch: number): void {
    const token = response.headers.get(CSRF_HEADER);
    if (token && epoch === this.sessionEpoch) {
      this.csrfToken = token;
    }
  }

  /** The token to echo on a mutation: the API's own copy, or the cookie same-origin. */
  private currentCsrfToken(): string | null {
    return this.csrfToken ?? readCsrfCookie();
  }

  /**
   * Makes the session good again. Concurrent callers of this tab share one attempt, and the
   * tabs of this browser take turns (lib/refresh-lock.ts). A tab that had to wait looks at the
   * session first, and refreshes it only when the other tab has not.
   */
  private refreshSession(): Promise<void> {
    if (this.refreshInFlight) return this.refreshInFlight;
    const refresh: Promise<void> = finishBeforeReload(
      withRefreshLock(async (waited) => {
        if (waited && (await this.sessionIsGood())) return;
        await this.sendRefresh();
      }).finally(() => {
        // A sign-in meanwhile may have made room for a refresh of the new session.
        if (this.refreshInFlight === refresh) {
          this.refreshInFlight = null;
        }
      })
    );
    this.refreshInFlight = refresh;
    return refresh;
  }

  /** Whether the API accepts the session cookies as they are now. */
  private async sessionIsGood(): Promise<boolean> {
    const epoch = this.sessionEpoch;
    const res = await safeFetch(`${API_BASE_URL}/auth/me`, {
      credentials: 'include',
      headers: { 'X-Request-ID': crypto.randomUUID() },
    });
    this.captureCsrfToken(res, epoch);
    return res.ok;
  }

  /**
   * One refresh via the HttpOnly refresh cookie.
   *
   * No X-CSRF-Token is sent on purpose: the backend exempts POST /auth/refresh
   * from CSRF validation (the same as POST /auth/login, see api/middleware/csrf.py),
   * so a CSRF check can never turn this into a 403 -> false "session expired".
   *
   * keepalive lets the answer arrive although the page is closed or reloaded meanwhile. The
   * API has used up the old refresh token by then, and a browser that never got the new
   * cookie would present the old one again.
   */
  private async sendRefresh(): Promise<void> {
    const epoch = this.sessionEpoch;
    const res = await safeFetch(`${API_BASE_URL}/auth/refresh`, {
      method: 'POST',
      keepalive: true,
      credentials: 'include',
      headers: { 'X-Request-ID': crypto.randomUUID() },
    });
    // A refresh keeps the session id, so the token normally comes back unchanged.
    // Capturing it is still right: it is harmless, and it covers the legacy path
    // where a refresh token from before sessions existed starts a new session and
    // so a new token, which the retry that follows has to send.
    this.captureCsrfToken(res, epoch);
    if (!res.ok) {
      throw await toHttpError(res);
    }
  }

  /**
   * A 401 that survives a silent-refresh attempt is terminal: log it, and for
   * anything other than the mount-time auth probe, tell subscribers the
   * session is gone so they can react (clear user state, show a toast).
   *
   * Notification is idempotent: concurrent requests can all land here for the
   * same expired session, but onSessionExpired should fire once, not once per
   * request. sessionExpiredNotified latches after the first call and is
   * cleared again by setOnSessionExpired (new subscriber) or by the next
   * successful response (the session is alive again, so a future expiry is a
   * new event worth notifying about).
   */
  private handleTerminalUnauthorized(isAuthProbe: boolean, endpoint: string, epoch: number): void {
    logger.debug('Session unauthorized', { endpoint, isAuthProbe });
    if (isAuthProbe || epoch !== this.sessionEpoch) return;
    if (this.sessionExpiredNotified) return;
    this.sessionExpiredNotified = true;
    this.onSessionExpired?.();
  }

  /** A request that went through shows its session alive, so a later expiry is worth a signal. */
  private rearmExpirySignal(epoch: number): void {
    if (epoch === this.sessionEpoch) {
      this.sessionExpiredNotified = false;
    }
  }

  /**
   * One silent refresh after a 401. When it fails, the session is over and this
   * throws UnauthorizedError, after notifying subscribers unless it was the probe.
   * It throws the same when a sign-in or a sign-out came in between, so nothing is retried.
   */
  private async refreshOrExpire(
    isAuthProbe: boolean,
    endpoint: string,
    epoch: number
  ): Promise<void> {
    try {
      await this.refreshSession();
    } catch (refreshError) {
      // A network/5xx refresh failure means the service is down, not that the
      // session is gone, so surface the typed error (letting react-query retry
      // and AuthContext show "service unavailable") instead of a false logout.
      if (epoch === this.sessionEpoch && isRefreshUnavailable(refreshError)) {
        throw refreshError;
      }
      this.handleTerminalUnauthorized(isAuthProbe, endpoint, epoch);
      throw new UnauthorizedError();
    }
    if (epoch !== this.sessionEpoch) {
      throw new UnauthorizedError();
    }
  }

  /**
   * The pipeline behind every JSON and streamed call: request ID and CSRF header,
   * credentials, and one silent refresh-and-retry on a 401. Returns the Response
   * once it is known to be ok, with its body untouched, so request<T>() can parse
   * it and requestStream() can hand it over to be read as a stream.
   */
  private async requestRaw(
    endpoint: string,
    options: RequestInit = {},
    opts: { isAuthProbe?: boolean; isRetry?: boolean } = {}
  ): Promise<Response> {
    const { isAuthProbe = false, isRetry = false } = opts;
    const epoch = this.sessionEpoch;
    const requestId = crypto.randomUUID();
    const method = options.method ?? 'GET';
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'X-Request-ID': requestId,
      ...(options.headers as Record<string, string>),
    };

    // Cookie-based session: echo the current CSRF token on mutating requests.
    if (MUTATING_METHODS.has(method.toUpperCase())) {
      const csrf = this.currentCsrfToken();
      if (csrf) {
        headers[CSRF_HEADER] = csrf;
      }
    }

    logger.debug('API request', { method, endpoint, requestId });

    const response = await safeFetch(`${API_BASE_URL}${endpoint}`, {
      ...options,
      credentials: 'include',
      headers,
    });

    this.captureCsrfToken(response, epoch);

    if (!response.ok) {
      // A 401 gets one silent-refresh-and-retry attempt before it is treated as
      // terminal. isAuthProbe only changes what happens once refresh also fails:
      // a probe (mount-time "am I logged in?" check) stays silent, everything
      // else notifies onSessionExpired.
      if (response.status === 401 && !isRetry && epoch === this.sessionEpoch) {
        await this.refreshOrExpire(isAuthProbe, endpoint, epoch);
        return this.requestRaw(endpoint, options, { isAuthProbe, isRetry: true });
      }

      const error = await toHttpError(response);
      if (isUnauthorized(error)) {
        this.handleTerminalUnauthorized(isAuthProbe, endpoint, epoch);
      } else {
        logger.error('API error', {
          method,
          endpoint,
          status: error.status,
          requestId,
          detail: error.message,
        });
      }

      throw error;
    }

    this.rearmExpirySignal(epoch);

    logger.debug('API response', { method, endpoint, status: response.status, requestId });

    return response;
  }

  /** One JSON call. A mutation also keeps the app from reloading itself until it is through. */
  private request<T>(
    endpoint: string,
    options: RequestInit = {},
    opts: { isAuthProbe?: boolean; isRetry?: boolean } = {}
  ): Promise<T> {
    const call = this.requestParsed<T>(endpoint, options, opts);
    const mutates = MUTATING_METHODS.has((options.method ?? 'GET').toUpperCase());
    return mutates ? finishBeforeReload(call) : call;
  }

  private async requestParsed<T>(
    endpoint: string,
    options: RequestInit,
    opts: { isAuthProbe?: boolean; isRetry?: boolean }
  ): Promise<T> {
    const response = await this.requestRaw(endpoint, options, opts);

    if (response.status === 204) {
      return undefined as T;
    }

    return response.json();
  }

  /**
   * Public escape hatch for a caller outside this class that needs the same
   * typed request/refresh/retry pipeline as every method below, without a
   * dedicated method here for its own endpoint. The endpoint string is the
   * caller's argument, so nothing endpoint-specific lives in this file.
   */
  async requestJson<T>(endpoint: string, init?: RequestInit): Promise<T> {
    return this.request<T>(endpoint, init);
  }

  /**
   * Like requestJson, but hands back the Response unread so the caller can read
   * its body as a ReadableStream. It runs through the same pipeline: credentials,
   * the CSRF header, and one silent refresh-and-retry on a 401. A non-2xx answer
   * before the stream opens is thrown as the usual typed error.
   */
  async requestStream(endpoint: string, init?: RequestInit): Promise<Response> {
    return this.requestRaw(endpoint, init);
  }

  /**
   * Shared 401-retry-with-refresh wrapper for the two endpoints that build
   * their own fetch calls instead of going through request() (FormData/Blob
   * bodies do not fit the JSON request() contract). Returns the raw Response
   * either way so the caller keeps its own success parsing (.json()/.blob())
   * and its own non-401 error fallback text.
   *
   * buildInit is a thunk rather than a static RequestInit so a retry after a
   * successful refresh reads a fresh CSRF token and request ID, not stale ones
   * captured before the refresh ran.
   */
  private async fetchWithRefresh(
    input: string,
    buildInit: () => RequestInit
  ): Promise<Response> {
    const epoch = this.sessionEpoch;
    const response = await safeFetch(input, buildInit());

    if (response.status !== 401) {
      if (response.ok) {
        this.rearmExpirySignal(epoch);
      }
      return response;
    }
    if (epoch !== this.sessionEpoch) return response;

    try {
      await this.refreshSession();
    } catch (refreshError) {
      if (epoch === this.sessionEpoch && isRefreshUnavailable(refreshError)) {
        throw refreshError;
      }
      this.handleTerminalUnauthorized(false, input, epoch);
      return response;
    }
    if (epoch !== this.sessionEpoch) return response;

    const retried = await safeFetch(input, buildInit());
    if (retried.status === 401) {
      this.handleTerminalUnauthorized(false, input, epoch);
    }
    if (retried.ok) {
      this.rearmExpirySignal(epoch);
    }
    return retried;
  }

  // Auth
  // Registration no longer signs anyone in: it only queues an activation
  // email, so there is no user object to return.
  async register(
    data: RegisterInput,
    language: SupportedLanguage,
    turnstileToken?: string | null
  ): Promise<void> {
    return this.request<void>('/auth/register', {
      method: 'POST',
      headers: { ...languageHeaders(language), ...turnstileHeaders(turnstileToken) },
      body: JSON.stringify(data),
    });
  }

  async login(
    email: string,
    password: string,
    turnstileToken?: string | null
  ): Promise<AuthResponse> {
    return finishBeforeReload(this.sendLogin(email, password, turnstileToken));
  }

  private async sendLogin(
    email: string,
    password: string,
    turnstileToken?: string | null
  ): Promise<AuthResponse> {
    const formData = new URLSearchParams();
    formData.append('username', email);
    formData.append('password', password);

    const response = await safeFetch(`${API_BASE_URL}/auth/login`, {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        ...turnstileHeaders(turnstileToken),
      },
      body: formData,
    });

    if (!response.ok) {
      logger.error('Login failed', { status: response.status });
      throw await toHttpError(response);
    }
    this.sessionChanged();
    // Sign-in is where the CSRF token starts; without picking it up here the first
    // mutation of the session would have to wait for a refresh or a reload.
    this.captureCsrfToken(response, this.sessionEpoch);
    // No session probe has to follow a sign-in, so its own answer re-arms the expiry signal.
    this.sessionExpiredNotified = false;

    // The session now lives in HttpOnly cookies set by the server; the body token is
    // ignored here and kept only for programmatic (non-browser) clients.
    return response.json();
  }

  /**
   * Revokes the session server-side and clears the HttpOnly cookies.
   *
   * Failure is reported, not swallowed: whether a sign-out that the server
   * refused should still empty the local session is AuthContext's call, and it
   * cannot make it if this reports success either way.
   */
  async logout(): Promise<void> {
    try {
      await this.request<void>('/auth/logout', { method: 'POST' }, { isAuthProbe: true });
    } finally {
      // The token dies with the session, and holding it would only feed a stale
      // value to whatever the next account on this tab does.
      this.sessionChanged();
      this.csrfToken = null;
    }
  }

  async forgotPassword(
    email: string,
    language: SupportedLanguage,
    turnstileToken?: string | null
  ): Promise<void> {
    return this.request<void>('/auth/forgot-password', {
      method: 'POST',
      headers: { ...languageHeaders(language), ...turnstileHeaders(turnstileToken) },
      body: JSON.stringify({ email }),
    });
  }

  async resetPassword(token: string, newPassword: string): Promise<void> {
    return this.request<void>('/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({ token, new_password: newPassword }),
    });
  }

  async verifyEmail(token: string, password: string, language: SupportedLanguage): Promise<void> {
    return this.request<void>('/auth/verify-email', {
      method: 'POST',
      body: JSON.stringify({ token, password, language }),
    });
  }

  async resendVerification(
    email: string,
    password: string,
    language: SupportedLanguage,
    turnstileToken?: string | null
  ): Promise<void> {
    return this.request<void>('/auth/resend-verification', {
      method: 'POST',
      headers: { ...languageHeaders(language), ...turnstileHeaders(turnstileToken) },
      body: JSON.stringify({ email, password }),
    });
  }

  // Users
  // Probes the session against /auth/me rather than the identical /users/me: it
  // returns the CSRF token alongside the profile, which is how a page reload gets
  // the token back before the user reaches for anything that mutates.
  async getCurrentUser(isAuthProbe = false): Promise<User> {
    return this.request<User>('/auth/me', {}, { isAuthProbe });
  }

  // Returns the user's full GDPR data export. The payload is only downloaded as
  // a file (never rendered), so it stays an opaque record instead of mirroring
  // the backend schema and risking drift.
  async exportData(): Promise<Record<string, unknown>> {
    return finishBeforeReload(this.request<Record<string, unknown>>('/users/me/export'));
  }

  async updateCurrentUser(data: UpdateUserInput): Promise<User> {
    return this.request<User>('/users/me', {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  }

  async changePassword(data: ChangePasswordInput): Promise<void> {
    return this.request<void>('/users/me/password', {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  }

  async deleteAccount(
    currentPassword: string,
    dispositions: ProjectDisposition[] = []
  ): Promise<void> {
    return this.request<void>('/users/me', {
      method: 'DELETE',
      body: JSON.stringify({ current_password: currentPassword, project_dispositions: dispositions }),
    });
  }

  async uploadPhoto(file: File): Promise<User> {
    return finishBeforeReload(this.sendPhoto(file));
  }

  private async sendPhoto(file: File): Promise<User> {
    const formData = new FormData();
    formData.append('file', file);

    const response = await this.fetchWithRefresh(`${API_BASE_URL}/users/me/photo`, () => {
      const headers: Record<string, string> = { 'X-Request-ID': crypto.randomUUID() };
      const csrf = this.currentCsrfToken();
      if (csrf) {
        headers[CSRF_HEADER] = csrf;
      }
      return { method: 'POST', credentials: 'include', headers, body: formData };
    });

    if (!response.ok) {
      logger.error('Photo upload failed', { status: response.status });
      throw await toHttpError(response);
    }

    return response.json();
  }

  async deletePhoto(): Promise<void> {
    return this.request<void>('/users/me/photo', {
      method: 'DELETE',
    });
  }

  // Projects
  async getProjects(params?: { limit?: number; cursor?: string }): Promise<ProjectListItem[]> {
    const query = new URLSearchParams();
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    if (params?.cursor !== undefined) query.set('cursor', params.cursor);
    const suffix = query.size > 0 ? `?${query.toString()}` : '';
    return this.request<ProjectListItem[]>(`/projects${suffix}`);
  }

  async getProject(id: string): Promise<ProjectWithRole> {
    return this.request<ProjectWithRole>(`/projects/${id}`);
  }

  async createProject(data: CreateProjectInput): Promise<Project> {
    return this.request<Project>('/projects', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }

  async updateProject(id: string, data: UpdateProjectInput): Promise<Project> {
    return this.request<Project>(`/projects/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    });
  }

  async deleteProject(id: string): Promise<void> {
    return this.request<void>(`/projects/${id}`, {
      method: 'DELETE',
    });
  }

  // Invitations
  async inviteExpert(projectId: string, email: string): Promise<SentInvitation> {
    return this.request<SentInvitation>(`/projects/${projectId}/invite`, {
      method: 'POST',
      body: JSON.stringify({ email }),
    });
  }

  async getInvitations(): Promise<Invitation[]> {
    return this.request<Invitation[]>('/invitations');
  }

  async acceptInvitation(invitationId: string): Promise<Member> {
    return this.request<Member>(`/invitations/${invitationId}/accept`, {
      method: 'POST',
    });
  }

  async declineInvitation(invitationId: string): Promise<void> {
    return this.request<void>(`/invitations/${invitationId}/decline`, {
      method: 'POST',
    });
  }

  // Project invitations
  async getProjectInvitations(projectId: string): Promise<ProjectInvitation[]> {
    return this.request<ProjectInvitation[]>(`/projects/${projectId}/invitations`);
  }

  async revokeInvitation(projectId: string, invitationId: string): Promise<void> {
    return this.request<void>(`/projects/${projectId}/invitations/${invitationId}`, {
      method: 'DELETE',
    });
  }

  // Members
  async getMembers(projectId: string): Promise<Member[]> {
    return this.request<Member[]>(`/projects/${projectId}/members`);
  }

  async removeMember(projectId: string, userId: string): Promise<void> {
    return this.request<void>(`/projects/${projectId}/members/${userId}`, {
      method: 'DELETE',
    });
  }

  async leaveProject(projectId: string): Promise<void> {
    return this.request<void>(`/projects/${projectId}/members/me`, {
      method: 'DELETE',
    });
  }

  async transferOwnership(projectId: string, newAdminId: string): Promise<Project> {
    return this.request<Project>(`/projects/${projectId}/transfer-ownership`, {
      method: 'POST',
      body: JSON.stringify({ new_admin_id: newAdminId }),
    });
  }

  // Opinions
  async getOpinions(projectId: string): Promise<Opinion[]> {
    return this.request<Opinion[]>(`/projects/${projectId}/opinions`);
  }

  async createOrUpdateOpinion(
    projectId: string,
    data: CreateOpinionInput
  ): Promise<Opinion> {
    return this.request<Opinion>(`/projects/${projectId}/opinions`, {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }

  async deleteOpinion(projectId: string): Promise<void> {
    return this.request<void>(`/projects/${projectId}/opinions`, {
      method: 'DELETE',
    });
  }

  // Results
  // The API answers 200 with a null body while there is no result yet; any
  // failure propagates so the caller can tell "no result" from "request failed".
  async getResult(projectId: string): Promise<CalculationResult | null> {
    return this.request<CalculationResult | null>(`/projects/${projectId}/result`);
  }

  // Downloads a project's BeCoMe result as a PDF or CSV file. Bearer auth means
  // it is fetched as a blob and saved client-side rather than via a plain link.
  async exportProjectResult(
    projectId: string,
    format: 'pdf' | 'csv',
    lang: string,
    theme: 'light' | 'dark'
  ): Promise<Blob> {
    return finishBeforeReload(this.fetchProjectResult(projectId, format, lang, theme));
  }

  private async fetchProjectResult(
    projectId: string,
    format: 'pdf' | 'csv',
    lang: string,
    theme: 'light' | 'dark'
  ): Promise<Blob> {
    const url =
      `${API_BASE_URL}/projects/${projectId}/result/export` +
      `?format=${format}&lang=${lang}&theme=${theme}`;
    const response = await this.fetchWithRefresh(url, () => ({
      credentials: 'include',
      headers: { 'X-Request-ID': crypto.randomUUID() },
    }));

    if (!response.ok) {
      logger.error('Result export failed', { projectId, format, status: response.status });
      throw await toHttpError(response);
    }

    return response.blob();
  }
}

export const api = new ApiClient();
