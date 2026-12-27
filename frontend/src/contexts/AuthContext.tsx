import React, {
  createContext,
  startTransition,
  useContext,
  useState,
  useEffect,
  useCallback,
  useMemo,
  useRef,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AuthResponse, User } from '@/types/api';
import { api } from '@/lib/api';
import { logger } from '@/lib/logger';
import { finishBeforeReload } from '@/lib/reload-hold';
import { openAuthBroadcast, type AuthBroadcast } from '@/lib/auth-broadcast';
import { isOfflineFailure, isUnauthorized, ForbiddenError } from '@/lib/errors';
import { useToast } from '@/hooks/use-toast';

type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated' | 'serviceUnavailable';

interface AuthContextType {
  readonly user: User | null;
  readonly status: AuthStatus;
  readonly isLoading: boolean;
  readonly isAuthenticated: boolean;
  readonly isServiceUnavailable: boolean;
  /** How many session checks have not reached the service, so that the next failure can be told from the last. */
  readonly failedChecks: number;
  /** Whether the browser was offline at the last of them. */
  readonly failedOffline: boolean;
  readonly login: (
    email: string,
    password: string,
    turnstileToken?: string | null
  ) => Promise<void>;
  readonly logout: () => Promise<void>;
  /**
   * Reads the session again. A quiet check leaves the status alone while its request is out,
   * so nothing on screen is rebuilt before it has found out. Resolves to whether it has: false
   * when the service was out of reach or a newer event took over.
   */
  readonly refreshUser: (options?: { quiet?: boolean }) => Promise<boolean>;
  /**
   * Updates the signed-in user with what the caller already holds (the response of a
   * write), without refreshUser's status flip to 'loading', which
   * makes ProtectedRoute swap the whole page for a loader and remount it. Fields left out
   * stay as they are, so of two writes that overlap neither takes back what the other wrote.
   */
  readonly setCurrentUser: (written: Pick<User, 'id'> & Partial<User>) => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

const signOutListeners = new Set<() => void>();
const signInListeners = new Set<(userId: string) => void>();

/**
 * Subscribes to every transition that ends an account's session in this tab: an
 * explicit sign-out, here or in another tab, an expired session, a session probe
 * refused with 401/403, and a probe or a sign-in that finds another account. Lets a
 * feature that holds per-user state outside this context drop it without this file
 * knowing the feature exists. Returns the unsubscribe function.
 */
export function registerSignOutListener(listener: () => void): () => void {
  signOutListeners.add(listener);
  return () => {
    signOutListeners.delete(listener);
  };
}

/**
 * Subscribes to every time this tab gets a user it did not hold: at the first
 * probe of a signed-in tab, at a sign-in, and at a probe that finds another
 * account. A tab that was not open when an account's session ended heard no
 * sign-out, so this is where a feature drops what that account left behind.
 * Returns the unsubscribe function.
 */
export function registerSignInListener(listener: (userId: string) => void): () => void {
  signInListeners.add(listener);
  return () => {
    signInListeners.delete(listener);
  };
}

// A throwing listener must not keep the rest from running, nor the caller from
// finishing its sign-in or sign-out.
function notifyListeners<Args extends unknown[]>(
  listeners: Set<(...args: Args) => void>,
  failureMessage: string,
  ...args: Args
) {
  listeners.forEach((listener) => {
    try {
      listener(...args);
    } catch (err) {
      logger.error(failureMessage, {
        error: err instanceof Error ? err.message : String(err),
      });
    }
  });
}

function notifySignOutListeners() {
  notifyListeners(signOutListeners, 'Sign-out listener failed');
}

export function AuthProvider({ children }: { readonly children: React.ReactNode }) {
  const queryClient = useQueryClient();
  // AuthProvider mounts outside BrowserRouter (see App.tsx), so it cannot use
  // routing hooks, but useToast and useTranslation work fine here.
  const { toast } = useToast();
  const { t: tCommon } = useTranslation();
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [failedChecks, setFailedChecks] = useState(0);
  const [failedOffline, setFailedOffline] = useState(false);
  // The channel to the other tabs, open while this provider is mounted, and the user this tab
  // holds, which a probe refused with 401/403 reads to tell a real sign-out from an anonymous
  // visitor's first probe. The ref changes in the same call as the state, so a reader that
  // runs between a change and the next render sees the user the tab holds now.
  const channelRef = useRef<AuthBroadcast | null>(null);
  const userRef = useRef<User | null>(null);
  // Counts the events that decide who is signed in: every probe (a session expiry runs one),
  // a received sign-out, a logout and a login. A probe that finds the count moved on when its
  // request settles is stale and applies nothing, so an old answer never undoes a newer one.
  const epochRef = useRef(0);
  // The epoch of the newest probe whose request has not settled, or null. A login that
  // finds it equal to the current epoch is about to invalidate a probe that was still
  // current, and must settle the tab itself, because that probe's answer will be discarded.
  const activeProbeEpochRef = useRef<number | null>(null);
  // How many probes have not settled, the stale ones included.
  const probesOutRef = useRef(0);
  // Counts the profile writes setCurrentUser accepted. A write is no session event, so it does
  // not move the epoch: a probe that settles with the same user after one keeps the newer profile,
  // and one that settles with another account still switches to it.
  const profileWriteSeqRef = useRef(0);
  const updateUser = useCallback((next: User | null) => {
    userRef.current = next;
    setUser(next);
  }, []);

  // The session has ended by a sign-out, here or in another tab. The cached queries go, so that
  // the next account on this tab cannot see them. `update` runs the change of what is on screen.
  const endSession = useCallback((update: (change: () => void) => void) => {
    epochRef.current += 1;
    update(() => {
      updateUser(null);
      setStatus('unauthenticated');
    });
    queryClient.clear();
    notifySignOutListeners();
  }, [queryClient, updateUser]);

  // A probe or a login answer found a signed-in session. Query keys are not scoped to a user,
  // so another account's cached data must go before this tab shows the new one, and the account
  // held so far has signed out for the listeners; the same user keeps the cache. A user the tab
  // did not hold is then announced to the sign-in listeners. writeSeq is the profile-write
  // count when the request started.
  const settleSignedIn = useCallback((userData: User, writeSeq: number) => {
    const held = userRef.current;
    if (held?.id !== userData.id) {
      if (held !== null) {
        queryClient.clear();
        notifySignOutListeners();
      }
      notifyListeners(signInListeners, 'Sign-in listener failed', userData.id);
    }
    // The request settles at an arbitrary moment, possibly while a prerendered page
    // is still hydrating. A transition keeps React from answering a plain update
    // by discarding the server HTML of a boundary that has not hydrated yet.
    startTransition(() => {
      // A profile saved while the request was out is newer than this copy of the same user.
      if (held === null || held.id !== userData.id || profileWriteSeqRef.current === writeSeq) {
        updateUser(userData);
      }
      setStatus('authenticated');
    });
  }, [queryClient, updateUser]);

  // The probe was refused with 401/403: the session is over. hadUser is whether the tab held
  // a user when the probe started.
  const settleRefused = useCallback((
    hadUser: boolean,
    announceSignOut: boolean,
    onRefused?: () => void
  ) => {
    startTransition(() => {
      updateUser(null);
      setStatus('unauthenticated');
    });
    // The next sign-in in this tab may be another account's: nothing of this one stays.
    if (hadUser) {
      queryClient.clear();
    }
    notifySignOutListeners();
    // An anonymous tab's probe changes nothing for the other tabs, and posting it could
    // sign out a tab that has just signed in.
    if (announceSignOut && hadUser) {
      channelRef.current?.post('signed-out');
    }
    onRefused?.();
  }, [queryClient, updateUser]);

  // announceSignOut is false for a probe another tab asked for: that tab already knows, and a
  // tab never answers a message by posting one. A quiet probe leaves the status alone while it
  // runs, so a check that may find the session fine does not swap the page for a loader.
  // onRefused runs once the probe was refused with 401/403 and the tab is signed out.
  const probeSession = useCallback(async (
    announceSignOut: boolean,
    { quiet = false, onRefused }: { quiet?: boolean; onRefused?: () => void } = {}
  ): Promise<boolean> => {
    const epoch = ++epochRef.current;
    // Read before the request: by the time it settles the user may be another event's.
    const hadUser = userRef.current !== null;
    const writeSeq = profileWriteSeqRef.current;
    activeProbeEpochRef.current = epoch;
    probesOutRef.current += 1;
    try {
      if (!quiet) {
        setStatus('loading');
      }
      // Probe the session via the HttpOnly cookie; isAuthProbe so an anonymous
      // visitor on a public page is not treated as a session failure.
      const userData = await api.getCurrentUser(true);
      if (epoch !== epochRef.current) {
        return false;
      }
      settleSignedIn(userData, writeSeq);
    } catch (err) {
      if (epoch !== epochRef.current) {
        return false;
      }
      if (isUnauthorized(err) || err instanceof ForbiddenError) {
        settleRefused(hadUser, announceSignOut, onRefused);
      } else {
        // Network/server trouble, not "not logged in": keep the distinction so the
        // UI can offer a retry instead of bouncing an authenticated user to /login.
        const offline = isOfflineFailure(err);
        startTransition(() => {
          setStatus('serviceUnavailable');
          setFailedChecks((count) => count + 1);
          setFailedOffline(offline);
        });
        logger.debug('Session probe unavailable', {
          error: err instanceof Error ? err.message : String(err),
        });
        return false;
      }
    } finally {
      probesOutRef.current -= 1;
      if (activeProbeEpochRef.current === epoch) {
        activeProbeEpochRef.current = null;
      }
    }
    return true;
  }, [settleSignedIn, settleRefused]);

  const refreshUser = useCallback(
    (options?: { quiet?: boolean }) => probeSession(true, options),
    [probeSession]
  );

  // A sign-out in another tab ends this session too, with no request: the server session is
  // already gone, and a tab that still showed the account would keep its cached queries and
  // the assistant's conversation. A sign-in in another tab replaces the session cookie, so
  // this tab re-reads it; finding another account notifies the sign-out listeners.
  useEffect(() => {
    const channel = openAuthBroadcast((type) => {
      // Before the probe below, whose answer is the first of the new session.
      api.sessionChanged();
      if (type === 'signed-out') {
        // A transition, like the probe's: this can arrive while a lazy page hydrates.
        endSession(startTransition);
      } else {
        void probeSession(false);
      }
    });
    channelRef.current = channel;
    return () => {
      channel.close();
      channelRef.current = null;
    };
  }, [endSession, probeSession]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial auth load on mount
    refreshUser();
  }, [refreshUser]);

  // Bridges the ApiClient's session-expiry signal (fired after a silent refresh fails on a
  // non-probe request) into auth state and a user-visible toast. The failed refresh may have
  // been sent with a cookie another tab has since replaced, so the signal only asks for a
  // check: the tab signs out, and says so, when the session itself is refused.
  useEffect(() => {
    api.setOnSessionExpired(() => {
      const check = probeSession(true, {
        quiet: true,
        onRefused: () =>
          toast({
            title: tCommon('errors.sessionExpiredTitle'),
            description: tCommon('errors.sessionExpired'),
            variant: 'destructive',
          }),
      });
      // Until the toast is up, which then holds the reload itself.
      void finishBeforeReload(check);
    });
    return () => api.setOnSessionExpired(null);
  }, [toast, tCommon, probeSession]);

  // The Turnstile token is the sign-in form's, not this context's: it is minted by the
  // widget on that page and passed straight through to the transport.
  const login = useCallback(async (
    email: string,
    password: string,
    turnstileToken?: string | null
  ) => {
    // A probe in flight now predates the session this login creates, and one that settles
    // while the request is out must not act on the tab as if nothing were happening.
    // One login at a time per tab: the sign-in form ignores a second submit while one is out
    // (useSubmitOnce in pages/Login), so this read and the epoch below are not raced.
    const probeInvalidated = activeProbeEpochRef.current === epochRef.current;
    const probeOut = probesOutRef.current > 0;
    const loginEpoch = ++epochRef.current;
    const writeSeq = profileWriteSeqRef.current;
    let answer: AuthResponse;
    try {
      answer = await api.login(email, password, turnstileToken);
    } catch (err) {
      // The invalidated probe left the tab in 'loading' and will not say otherwise. A newer
      // event during the request (a logout, an expiry, another login) has settled the tab
      // already, and a probe now would overwrite what it decided.
      if (probeInvalidated && epochRef.current === loginEpoch) {
        await finishBeforeReload(probeSession(false));
      }
      throw err;
    }
    channelRef.current?.post('signed-in');
    // The answer's user holds only if nothing has decided anew who is signed in while the
    // request was out. The tabs share the cookie jar, so after such an event only the server
    // knows whose session this is. The same goes for any probe that was out when the login
    // started: a refresh it sent can still leave the cookies of the session before. An API
    // deployed before the field sends no user.
    if (answer.user && !probeOut && epochRef.current === loginEpoch) {
      settleSignedIn(answer.user, writeSeq);
    } else {
      await refreshUser();
    }
  }, [refreshUser, probeSession, settleSignedIn]);

  const logout = useCallback(async () => {
    let logoutFailed = false;
    let logoutError: unknown;
    try {
      await api.logout();
    } catch (err) {
      // A server that refuses the sign-out is no reason to leave the user holding a
      // session they believe they closed. On a shared machine that is the worse
      // outcome of the two. Clear the local session below regardless, but keep the
      // failure and re-throw once it is clean: swallowing it entirely would make a
      // failed sign-out look identical to a real one, and the caller is what can
      // tell the user the server session may still be alive.
      logoutFailed = true;
      logoutError = err;
      logger.debug('Logout request failed; clearing the local session anyway', { error: err });
    }
    endSession((change) => change());
    channelRef.current?.post('signed-out');
    if (logoutFailed) {
      throw logoutError;
    }
  }, [endSession]);

  // A successful write proves the session was valid, so a status a probe left at 'loading'
  // settles here. A tab that holds no user, or another account's, ignores it: the write's
  // response arrived after a sign-out or a switch of account, and it must not undo either.
  // The epoch stays: a profile write must not discard a session check in flight, which may
  // be about to show another account.
  const setCurrentUser = useCallback((written: Pick<User, 'id'> & Partial<User>) => {
    const held = userRef.current;
    if (held === null || held.id !== written.id) {
      return;
    }
    profileWriteSeqRef.current += 1;
    updateUser({ ...held, ...written });
    setStatus((current) => (current === 'loading' ? 'authenticated' : current));
  }, [updateUser]);

  const value = useMemo(() => ({
    user,
    status,
    isLoading: status === 'loading',
    isAuthenticated: status === 'authenticated',
    isServiceUnavailable: status === 'serviceUnavailable',
    failedChecks,
    failedOffline,
    login,
    logout,
    refreshUser,
    setCurrentUser,
  }), [user, status, failedChecks, failedOffline, login, logout, refreshUser, setCurrentUser]);

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
