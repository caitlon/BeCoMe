import { renderHook, act, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  useAuth,
  registerSignInListener,
  registerSignOutListener,
} from '@/contexts/AuthContext'
import { useToast } from '@/hooks/use-toast'
import { api } from '@/lib/api'
import { UnauthorizedError, ForbiddenError, ServerError, NetworkError } from '@/lib/errors'
import { isReloadHeld } from '@/lib/reload-hold'
import { User } from '@/types/api'
import { createUser } from '@tests/factories/user'
import { AuthTestProviders, mountTab, otherTab } from '@tests/support/auth-tab'
import { deferred } from '@tests/support/deferred'
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel'

vi.mock('@/lib/api', () => ({
  api: {
    getCurrentUser: vi.fn(),
    login: vi.fn(),
    logout: vi.fn(),
    setOnSessionExpired: vi.fn(),
    sessionChanged: vi.fn(),
  },
}))

describe('AuthContext', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('throws error when useAuth is used outside AuthProvider', () => {
    const consoleErrorSpy = vi
      .spyOn(console, 'error')
      .mockImplementation(() => {});
    try {
      expect(() => renderHook(() => useAuth())).toThrow(
        'useAuth must be used within an AuthProvider'
      );
    } finally {
      consoleErrorSpy.mockRestore();
    }
  })

  it('sets isAuthenticated to true when user exists', async () => {
    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    expect(result.current.isAuthenticated).toBe(true)
    expect(result.current.status).toBe('authenticated')
    expect(result.current.user).toEqual(mockUser)
  })

  it('sets isAuthenticated to false when there is no active session', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new UnauthorizedError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    expect(result.current.isAuthenticated).toBe(false)
    expect(result.current.status).toBe('unauthenticated')
    expect(result.current.user).toBeNull()
  })

  it('treats a forbidden probe the same as an unauthenticated session', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new ForbiddenError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    expect(result.current.status).toBe('unauthenticated')
    expect(result.current.isAuthenticated).toBe(false)
  })

  it('sets status to serviceUnavailable on a ServerError, without treating it as logged out', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new ServerError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.status).toBe('serviceUnavailable')
    })

    expect(result.current.isLoading).toBe(false)
    expect(result.current.isAuthenticated).toBe(false)
    expect(result.current.isServiceUnavailable).toBe(true)
    expect(result.current.user).toBeNull()
  })

  it('sets status to serviceUnavailable on a NetworkError', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new NetworkError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.status).toBe('serviceUnavailable')
    })

    expect(result.current.isAuthenticated).toBe(false)
    expect(result.current.isServiceUnavailable).toBe(true)
  })

  it('refreshUser flips status to loading before the request settles', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new ServerError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.status).toBe('serviceUnavailable')
    })

    let resolveRetry!: (user: User) => void
    vi.mocked(api.getCurrentUser).mockImplementationOnce(
      () => new Promise<User>((resolve) => { resolveRetry = resolve })
    )

    let retryPromise: Promise<boolean>
    act(() => {
      retryPromise = result.current.refreshUser()
    })

    expect(result.current.status).toBe('loading')

    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    await act(async () => {
      resolveRetry(mockUser)
      await retryPromise!
    })

    expect(result.current.status).toBe('authenticated')
  })

  it('a quiet refreshUser leaves the status alone while its request is out, so a retry rebuilds nothing', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new ServerError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.status).toBe('serviceUnavailable')
    })

    let resolveRetry!: (user: User) => void
    vi.mocked(api.getCurrentUser).mockImplementationOnce(
      () => new Promise<User>((resolve) => { resolveRetry = resolve })
    )

    let retryPromise: Promise<boolean>
    act(() => {
      retryPromise = result.current.refreshUser({ quiet: true })
    })

    expect(result.current.status).toBe('serviceUnavailable')

    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    await act(async () => {
      resolveRetry(mockUser)
      expect(await retryPromise!).toBe(true)
    })

    expect(result.current.status).toBe('authenticated')
  })

  it('setCurrentUser leaves the fields it is not given as they are', async () => {
    vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1', first_name: 'Old' }))
    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })
    await waitFor(() => expect(result.current.status).toBe('authenticated'))

    act(() => {
      result.current.setCurrentUser(createUser({ id: '1', first_name: 'New' }))
      result.current.setCurrentUser({ id: '1', photo_url: null })
      result.current.setCurrentUser({ id: '2', first_name: 'Stranger' })
    })

    expect(result.current.user).toMatchObject({ first_name: 'New', photo_url: null })
  })

  it.each([
    ['has not found out, and counts it, when the service cannot be reached', new NetworkError(), false, 2],
    ['has found out when the session is refused', new UnauthorizedError(), true, 1],
  ])('refreshUser answers that it %s', async (_case, error, outcome, failedChecks) => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new ServerError())
    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })
    await waitFor(() => {
      expect(result.current.status).toBe('serviceUnavailable')
    })
    vi.mocked(api.getCurrentUser).mockRejectedValueOnce(error)

    await act(async () => {
      expect(await result.current.refreshUser()).toBe(outcome)
    })
    expect(result.current.failedChecks).toBe(failedChecks)
  })

  it.each([
    ['a user', (check: ReturnType<typeof deferred<User>>) => check.resolve(createUser({ id: '1' }))],
    ['no service', (check: ReturnType<typeof deferred<User>>) => check.reject(new ServerError())],
  ])('refreshUser answers that it has not found out for a check that a newer one overtook, which found %s', async (_case, settle) => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new ServerError())
    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })
    await waitFor(() => {
      expect(result.current.status).toBe('serviceUnavailable')
    })
    const overtaken = deferred<User>()
    vi.mocked(api.getCurrentUser).mockReturnValueOnce(overtaken.promise)

    let first!: Promise<boolean>
    await act(async () => {
      first = result.current.refreshUser()
      await result.current.refreshUser()
    })
    await act(async () => {
      settle(overtaken)
      expect(await first).toBe(false)
    })
    expect(result.current.failedChecks).toBe(2)
  })

  it('setCurrentUser replaces the user without a request or a status change', async () => {
    const mockUser = createUser({ id: '1', assistant_objection: false })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.status).toBe('authenticated')
    })
    vi.mocked(api.getCurrentUser).mockClear()

    const updated = { ...mockUser, assistant_objection: true }
    act(() => {
      result.current.setCurrentUser(updated)
    })

    expect(result.current.user).toEqual(updated)
    expect(result.current.status).toBe('authenticated')
    expect(api.getCurrentUser).not.toHaveBeenCalled()
  })

  it('login calls api.login and refreshes user', async () => {
    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    vi.mocked(api.login).mockResolvedValue({ access_token: 'new-token', token_type: 'bearer' })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    await act(async () => {
      await result.current.login('test@example.com', 'password')
    })

    // A caller that passes no Turnstile token still reaches api.login with a third
    // argument: AuthContext forwards whatever it was given, undefined included.
    expect(api.login).toHaveBeenCalledWith('test@example.com', 'password', undefined)
  })

  it('login forwards the Turnstile token through to api.login', async () => {
    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    vi.mocked(api.login).mockResolvedValue({ access_token: 'new-token', token_type: 'bearer' })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    await act(async () => {
      await result.current.login('test@example.com', 'password', 'turnstile-token-1')
    })

    expect(api.login).toHaveBeenCalledWith('test@example.com', 'password', 'turnstile-token-1')
  })

  it('logout clears user and calls api.logout', async () => {
    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isAuthenticated).toBe(true)
    })

    await act(async () => {
      await result.current.logout()
    })

    expect(api.logout).toHaveBeenCalled()
    expect(result.current.user).toBeNull()
    expect(result.current.isAuthenticated).toBe(false)
    expect(result.current.status).toBe('unauthenticated')
  })

  it('clears the local session and propagates the failure when the logout request fails', async () => {
    // A server that refuses the sign-out must not leave the user signed in. This is
    // what a cookie-authenticated logout looked like on every deploy: the SPA could
    // not read the csrf_token cookie, so the request came back 403. Clearing the
    // local session is not enough on its own though, since a caller that never learns
    // the server-side session survived would show the exact same success state as
    // a real sign-out, which is worse than an error on a shared machine.
    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)
    // Once, not for the rest of the file: clearAllMocks resets recorded calls but
    // leaves an implementation in place, and the cases after this one expect a
    // logout that succeeds.
    vi.mocked(api.logout).mockRejectedValueOnce(new ForbiddenError('CSRF token missing or invalid'))

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isAuthenticated).toBe(true)
    })

    // Catch inside act() rather than asserting on the rejected act() promise itself:
    // act() only flushes the state updates queued before the throw when its own
    // callback settles without rejecting, so the throw is captured here and
    // checked on the side, letting the surrounding act() see a normal resolution.
    let caughtError: unknown
    await act(async () => {
      try {
        await result.current.logout()
      } catch (err) {
        caughtError = err
      }
    })

    expect(caughtError).toBeInstanceOf(Error)
    expect((caughtError as Error).message).toBe('CSRF token missing or invalid')
    expect(result.current.user).toBeNull()
    expect(result.current.isAuthenticated).toBe(false)
    expect(result.current.status).toBe('unauthenticated')
  })

  it('drops cached queries on logout so the next account cannot see them', async () => {
    const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
    vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

    const { result, queryClient } = mountTab(useAuth)

    await waitFor(() => {
      expect(result.current.isAuthenticated).toBe(true)
    })

    queryClient.setQueryData(['projects'], [{ id: 'p1' }])

    await act(async () => {
      await result.current.logout()
    })

    expect(queryClient.getQueryData(['projects'])).toBeUndefined()
  })

  it('clears the user when the session probe fails', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new UnauthorizedError('Token expired'))

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    expect(result.current.user).toBeNull()
    expect(result.current.isAuthenticated).toBe(false)
  })

  it('propagates login error to caller', async () => {
    vi.mocked(api.getCurrentUser).mockRejectedValue(new UnauthorizedError())

    const { result } = renderHook(() => useAuth(), {
      wrapper: AuthTestProviders,
    })

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false)
    })

    vi.mocked(api.login).mockRejectedValue(new Error('Invalid credentials'))

    await expect(
      act(async () => {
        await result.current.login('bad@example.com', 'wrong')
      })
    ).rejects.toThrow('Invalid credentials')
  })

  describe('onSessionExpired bridge', () => {
    it('registers a callback with the api client on mount and clears it on unmount', async () => {
      vi.mocked(api.getCurrentUser).mockRejectedValue(new UnauthorizedError())

      const { unmount } = renderHook(() => useAuth(), {
        wrapper: AuthTestProviders,
      })

      await waitFor(() => {
        expect(api.setOnSessionExpired).toHaveBeenCalledWith(expect.any(Function))
      })

      unmount()

      expect(api.setOnSessionExpired).toHaveBeenLastCalledWith(null)
    })

    it('clears the user, flips to unauthenticated, and shows a toast when the session expires', async () => {
      const mockUser = createUser({ id: '1', email: 'test@example.com', first_name: 'Test' })
      vi.mocked(api.getCurrentUser).mockResolvedValue(mockUser)

      const { result } = renderHook(
        () => ({ auth: useAuth(), toastState: useToast() }),
        { wrapper: AuthTestProviders }
      )

      await waitFor(() => {
        expect(result.current.auth.isAuthenticated).toBe(true)
      })

      const onSessionExpired = vi.mocked(api.setOnSessionExpired).mock.calls[0][0]
      vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new UnauthorizedError())

      await act(async () => {
        onSessionExpired?.()
        // The app must not reload itself before the toast below is up.
        expect(isReloadHeld()).toBe(true)
      })

      await waitFor(() => {
        expect(result.current.auth.isAuthenticated).toBe(false)
      })

      expect(result.current.auth.user).toBeNull()
      expect(result.current.auth.status).toBe('unauthenticated')
      expect(result.current.toastState.toasts[0]).toMatchObject({
        title: 'Session expired',
        description: 'Your session has expired. Please sign in again.',
        variant: 'destructive',
      })
    })
  })

  describe('registerSignOutListener', () => {
    // Listeners live in a module-level set, so any a test leaves behind would fire in later tests.
    const unsubscribers: Array<() => void> = []
    const track = (unsubscribe: () => void) => unsubscribers.push(unsubscribe)

    afterEach(() => {
      unsubscribers.splice(0).forEach((unsubscribe) => unsubscribe())
    })

    it('fires on logout', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      vi.mocked(api.logout).mockResolvedValue(undefined)
      const listener = vi.fn()
      track(registerSignOutListener(listener))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })
      expect(listener).not.toHaveBeenCalled()

      await act(async () => {
        await result.current.logout()
      })

      expect(listener).toHaveBeenCalledTimes(1)
    })

    it('fires when the session expires', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      const listener = vi.fn()
      track(registerSignOutListener(listener))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })

      const onSessionExpired = vi.mocked(api.setOnSessionExpired).mock.calls[0][0]
      vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new UnauthorizedError())
      await act(async () => {
        onSessionExpired?.()
      })

      expect(listener).toHaveBeenCalledTimes(1)
    })

    it('fires when the session probe is refused with 401 or 403', async () => {
      vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new UnauthorizedError())
      const listener = vi.fn()
      track(registerSignOutListener(listener))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.status).toBe('unauthenticated')
      })
      expect(listener).toHaveBeenCalledTimes(1)

      vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new ForbiddenError('nope'))
      await act(async () => {
        await result.current.refreshUser()
      })

      expect(listener).toHaveBeenCalledTimes(2)
    })

    it('stays silent when the probe fails for a non-auth reason', async () => {
      vi.mocked(api.getCurrentUser).mockRejectedValue(new ServerError('boom'))
      const listener = vi.fn()
      track(registerSignOutListener(listener))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.status).toBe('serviceUnavailable')
      })

      expect(listener).not.toHaveBeenCalled()
    })

    it('fires once when a probe finds another account, and not for the same one', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      const listener = vi.fn()
      track(registerSignOutListener(listener))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })

      await act(async () => {
        await result.current.refreshUser()
      })

      expect(listener).not.toHaveBeenCalled()

      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '2' }))
      await act(async () => {
        await result.current.refreshUser()
      })

      expect(result.current.user?.id).toBe('2')
      expect(listener).toHaveBeenCalledTimes(1)
    })

    it('stops calling a listener once it is unsubscribed', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      vi.mocked(api.logout).mockResolvedValue(undefined)
      const listener = vi.fn()
      registerSignOutListener(listener)()

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })
      await act(async () => {
        await result.current.logout()
      })

      expect(listener).not.toHaveBeenCalled()
    })

    it('keeps notifying the rest, and lets logout resolve, when one listener throws', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      vi.mocked(api.logout).mockResolvedValue(undefined)
      const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
      const throwing = vi.fn(() => {
        throw new Error('listener blew up')
      })
      const healthy = vi.fn()
      track(registerSignOutListener(throwing))
      track(registerSignOutListener(healthy))

      try {
        const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
        await waitFor(() => {
          expect(result.current.isAuthenticated).toBe(true)
        })

        await act(async () => {
          await expect(result.current.logout()).resolves.toBeUndefined()
        })

        expect(throwing).toHaveBeenCalledTimes(1)
        expect(healthy).toHaveBeenCalledTimes(1)
        expect(result.current.status).toBe('unauthenticated')
      } finally {
        consoleErrorSpy.mockRestore()
      }
    })

    it('logs a listener that throws a non-Error value by its string form', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      vi.mocked(api.logout).mockResolvedValue(undefined)
      const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
      track(
        registerSignOutListener(() => {
          throw 'plain string failure'
        })
      )

      try {
        const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
        await waitFor(() => {
          expect(result.current.isAuthenticated).toBe(true)
        })

        await act(async () => {
          await result.current.logout()
        })

        expect(consoleErrorSpy).toHaveBeenCalledWith('[ERROR] Sign-out listener failed', {
          error: 'plain string failure',
        })
      } finally {
        consoleErrorSpy.mockRestore()
      }
    })

    it('notifies only after the query cache is cleared', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      vi.mocked(api.logout).mockResolvedValue(undefined)
      const { result, queryClient } = mountTab(useAuth)
      let cacheSeenByListener: unknown = 'not called'
      track(
        registerSignOutListener(() => {
          cacheSeenByListener = queryClient.getQueryData(['projects'])
        })
      )

      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })
      queryClient.setQueryData(['projects'], [{ id: 'p1' }])

      await act(async () => {
        await result.current.logout()
      })

      expect(cacheSeenByListener).toBeUndefined()
    })
  })

  describe('registerSignInListener', () => {
    const unsubscribers: Array<() => void> = []
    const track = (unsubscribe: () => void) => unsubscribers.push(unsubscribe)

    afterEach(() => {
      unsubscribers.splice(0).forEach((unsubscribe) => unsubscribe())
    })

    it('gets the id of the user the first probe finds, and nothing for a re-read of them', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      const listener = vi.fn()
      track(registerSignInListener(listener))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })
      expect(listener).toHaveBeenCalledExactlyOnceWith('1')

      await act(async () => {
        await result.current.refreshUser()
      })

      expect(listener).toHaveBeenCalledTimes(1)
    })

    it('gets the new id when a probe finds another account, after the sign-out listeners', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      const calls: string[] = []
      track(registerSignInListener((userId) => calls.push(`sign-in ${userId}`)))
      track(registerSignOutListener(() => calls.push('sign-out')))

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })

      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '2' }))
      await act(async () => {
        await result.current.refreshUser()
      })

      expect(calls).toEqual(['sign-in 1', 'sign-out', 'sign-in 2'])
    })

    it.each([
      ['a 401', new UnauthorizedError()],
      ['a 403', new ForbiddenError('nope')],
      ['a server error', new ServerError('boom')],
    ])(
      'stays silent when the probe fails with %s',
      async (_case, failure) => {
        vi.mocked(api.getCurrentUser).mockRejectedValue(failure)
        const listener = vi.fn()
        track(registerSignInListener(listener))

        const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
        await waitFor(() => {
          expect(result.current.isLoading).toBe(false)
        })

        expect(listener).not.toHaveBeenCalled()
      }
    )

    it('stops calling a listener once it is unsubscribed', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      const listener = vi.fn()
      registerSignInListener(listener)()

      const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
      await waitFor(() => {
        expect(result.current.isAuthenticated).toBe(true)
      })

      expect(listener).not.toHaveBeenCalled()
    })

    it('keeps notifying the rest, and signs the tab in, when one listener throws', async () => {
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))
      const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
      const throwing = vi.fn(() => {
        throw new Error('listener blew up')
      })
      const healthy = vi.fn()
      track(registerSignInListener(throwing))
      track(registerSignInListener(healthy))

      try {
        const { result } = renderHook(() => useAuth(), { wrapper: AuthTestProviders })
        await waitFor(() => {
          expect(result.current.isAuthenticated).toBe(true)
        })

        expect(healthy).toHaveBeenCalledExactlyOnceWith('1')
        expect(result.current.user?.id).toBe('1')
        expect(consoleErrorSpy).toHaveBeenCalledWith('[ERROR] Sign-in listener failed', {
          error: 'listener blew up',
        })
      } finally {
        consoleErrorSpy.mockRestore()
      }
    })
  })

  describe('a login answer that carries the user', () => {
    const unsubscribers: Array<() => void> = []
    const track = (unsubscribe: () => void) => unsubscribers.push(unsubscribe)

    beforeEach(() => {
      // Not only the recorded calls: a queued Once from another test must not answer here.
      vi.mocked(api.getCurrentUser).mockReset()
      vi.mocked(api.login).mockReset()
      FakeBroadcastChannel.reset()
      vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel)
    })

    afterEach(() => {
      unsubscribers.splice(0).forEach((unsubscribe) => unsubscribe())
      vi.unstubAllGlobals()
    })

    type LoginAnswer = Awaited<ReturnType<typeof api.login>>

    const answerFor = (user: User): LoginAnswer => ({
      access_token: 'new-token',
      token_type: 'bearer',
      user,
    })

    // The mount probe is over and forgotten, so a later call to getCurrentUser is the login's.
    async function anonymousTab() {
      vi.mocked(api.getCurrentUser).mockRejectedValueOnce(new UnauthorizedError())
      const tab = mountTab(useAuth)
      await waitFor(() => expect(tab.result.current.status).toBe('unauthenticated'))
      vi.mocked(api.getCurrentUser).mockClear()
      return tab
    }

    async function tabHolding(user: User) {
      vi.mocked(api.getCurrentUser).mockResolvedValueOnce(user)
      const tab = mountTab(useAuth)
      await waitFor(() => expect(tab.result.current.status).toBe('authenticated'))
      vi.mocked(api.getCurrentUser).mockClear()
      return tab
    }

    it('signs the tab in as that user without asking the server again', async () => {
      const user = createUser({ id: '1', first_name: 'Answered' })
      const tab = await anonymousTab()
      vi.mocked(api.login).mockResolvedValue(answerFor(user))

      await act(async () => {
        await tab.result.current.login('a@example.com', 'pw')
      })

      expect(tab.result.current.status).toBe('authenticated')
      expect(tab.result.current.user).toEqual(user)
      expect(api.getCurrentUser).not.toHaveBeenCalled()
    })

    it('tells the other tabs and runs the sign-in listeners once', async () => {
      const tab = await anonymousTab()
      const other = otherTab()
      const signedIn = vi.fn()
      const signedOut = vi.fn()
      track(registerSignInListener(signedIn))
      track(registerSignOutListener(signedOut))
      vi.mocked(api.login).mockResolvedValue(answerFor(createUser({ id: '1' })))

      await act(async () => {
        await tab.result.current.login('a@example.com', 'pw')
      })

      expect(other.received).toEqual([{ type: 'signed-in' }])
      expect(signedIn).toHaveBeenCalledExactlyOnceWith('1')
      expect(signedOut).not.toHaveBeenCalled()
    })

    it('drops the cache of another account the tab held, and signs that one out first', async () => {
      const tab = await tabHolding(createUser({ id: '1' }))
      tab.queryClient.setQueryData(['projects'], [{ id: 'p1' }])
      const calls: string[] = []
      track(registerSignInListener((userId) => calls.push(`sign-in ${userId}`)))
      track(registerSignOutListener(() => calls.push('sign-out')))
      vi.mocked(api.login).mockResolvedValue(answerFor(createUser({ id: '2' })))

      await act(async () => {
        await tab.result.current.login('b@example.com', 'pw')
      })

      expect(tab.result.current.user?.id).toBe('2')
      expect(tab.queryClient.getQueryData(['projects'])).toBeUndefined()
      expect(calls).toEqual(['sign-out', 'sign-in 2'])
    })

    it('keeps the cache and runs no listener for the account the tab already holds', async () => {
      const tab = await tabHolding(createUser({ id: '1', first_name: 'Before' }))
      tab.queryClient.setQueryData(['projects'], [{ id: 'p1' }])
      const signedIn = vi.fn()
      const signedOut = vi.fn()
      track(registerSignInListener(signedIn))
      track(registerSignOutListener(signedOut))
      vi.mocked(api.login).mockResolvedValue(
        answerFor(createUser({ id: '1', first_name: 'After' }))
      )

      await act(async () => {
        await tab.result.current.login('a@example.com', 'pw')
      })

      expect(tab.result.current.user?.first_name).toBe('After')
      expect(tab.queryClient.getQueryData(['projects'])).toEqual([{ id: 'p1' }])
      expect(signedIn).not.toHaveBeenCalled()
      expect(signedOut).not.toHaveBeenCalled()
    })

    it('asks the server when the answer has no user, as an older API sends it', async () => {
      const tab = await anonymousTab()
      const other = otherTab()
      vi.mocked(api.login).mockResolvedValue({ access_token: 't', token_type: 'bearer' })
      vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '1' }))

      await act(async () => {
        await tab.result.current.login('a@example.com', 'pw')
      })

      expect(api.getCurrentUser).toHaveBeenCalledTimes(1)
      expect(tab.result.current.user?.id).toBe('1')
      expect(tab.result.current.status).toBe('authenticated')
      expect(other.received).toEqual([{ type: 'signed-in' }])
    })

    it.each([
      // A sign-out only drops the session; a sign-in makes the tab probe for it at once.
      ['signed-out', 1],
      ['signed-in', 2],
    ])(
      'leaves the answer aside and asks the server after %s from another tab during the request',
      async (type, probes) => {
        const tab = await anonymousTab()
        const signedIn = vi.fn()
        track(registerSignInListener(signedIn))
        const request = deferred<LoginAnswer>()
        vi.mocked(api.login).mockReturnValueOnce(request.promise)
        // What the cookie jar holds by then is for the server to say.
        vi.mocked(api.getCurrentUser).mockResolvedValue(createUser({ id: '2' }))

        let login!: Promise<void>
        act(() => {
          login = tab.result.current.login('a@example.com', 'pw')
        })
        await act(async () => {
          otherTab().channel.postMessage({ type })
        })
        await act(async () => {
          request.resolve(answerFor(createUser({ id: '1' })))
          await login
        })

        expect(tab.result.current.user?.id).toBe('2')
        expect(tab.result.current.status).toBe('authenticated')
        expect(api.getCurrentUser).toHaveBeenCalledTimes(probes)
        expect(signedIn).not.toHaveBeenCalledWith('1')
      }
    )

    it.each([
      [
        'refused with 401',
        (probe: ReturnType<typeof deferred<User>>) => probe.reject(new UnauthorizedError()),
      ],
      [
        'answering another user',
        (probe: ReturnType<typeof deferred<User>>) => probe.resolve(createUser({ id: '9' })),
      ],
    ])(
      'gives way to the server while the mount probe is out, and is not undone by it, %s',
      async (_case, settle) => {
        const mountProbe = deferred<User>()
        vi.mocked(api.getCurrentUser)
          .mockReturnValueOnce(mountProbe.promise)
          .mockResolvedValueOnce(createUser({ id: '1' }))
        const tab = mountTab(useAuth)
        const signedOut = vi.fn()
        track(registerSignOutListener(signedOut))
        vi.mocked(api.login).mockResolvedValue(answerFor(createUser({ id: '1' })))

        expect(tab.result.current.status).toBe('loading')
        await act(async () => {
          await tab.result.current.login('a@example.com', 'pw')
        })
        expect(tab.result.current.status).toBe('authenticated')
        await act(async () => {
          settle(mountProbe)
        })

        expect(tab.result.current.status).toBe('authenticated')
        expect(tab.result.current.user?.id).toBe('1')
        expect(signedOut).not.toHaveBeenCalled()
        expect(api.getCurrentUser).toHaveBeenCalledTimes(2)
      }
    )

    it('gives way to the server while an older probe is out, although a newer one has settled', async () => {
      const mountProbe = deferred<User>()
      vi.mocked(api.getCurrentUser)
        .mockReturnValueOnce(mountProbe.promise)
        .mockRejectedValueOnce(new UnauthorizedError())
        .mockResolvedValueOnce(createUser({ id: '1' }))
      const tab = mountTab(useAuth)
      const other = otherTab()
      vi.mocked(api.login)
        .mockRejectedValueOnce(new Error('Invalid credentials'))
        .mockResolvedValueOnce(answerFor(createUser({ id: '1' })))

      await act(async () => {
        await expect(tab.result.current.login('a@example.com', 'wrong')).rejects.toThrow()
      })
      await act(async () => {
        await tab.result.current.login('a@example.com', 'pw')
      })

      expect(api.getCurrentUser).toHaveBeenCalledTimes(3)
      expect(tab.result.current.user?.id).toBe('1')
      expect(other.received).toEqual([{ type: 'signed-in' }])
    })

    it('keeps a profile write made while the request was out', async () => {
      const tab = await tabHolding(createUser({ id: '1', first_name: 'Old' }))
      const request = deferred<LoginAnswer>()
      vi.mocked(api.login).mockReturnValueOnce(request.promise)

      let login!: Promise<void>
      act(() => {
        login = tab.result.current.login('a@example.com', 'pw')
      })
      act(() => {
        tab.result.current.setCurrentUser(createUser({ id: '1', first_name: 'Renamed' }))
      })
      await act(async () => {
        request.resolve(answerFor(createUser({ id: '1', first_name: 'Old' })))
        await login
      })

      expect(tab.result.current.user?.first_name).toBe('Renamed')
      expect(tab.result.current.status).toBe('authenticated')
      expect(api.getCurrentUser).not.toHaveBeenCalled()
    })

    it('changes nothing when the login is refused, and tells the other tabs of the next one', async () => {
      const tab = await anonymousTab()
      const other = otherTab()
      const signedIn = vi.fn()
      const signedOut = vi.fn()
      track(registerSignInListener(signedIn))
      track(registerSignOutListener(signedOut))
      vi.mocked(api.login)
        .mockRejectedValueOnce(new Error('Invalid credentials'))
        .mockResolvedValueOnce(answerFor(createUser({ id: '1' })))

      await act(async () => {
        await expect(tab.result.current.login('a@example.com', 'wrong')).rejects.toThrow(
          'Invalid credentials'
        )
      })

      expect(tab.result.current.status).toBe('unauthenticated')
      expect(tab.result.current.user).toBeNull()
      expect(api.getCurrentUser).not.toHaveBeenCalled()
      expect(signedIn).not.toHaveBeenCalled()
      expect(signedOut).not.toHaveBeenCalled()
      expect(other.received).toEqual([])

      await act(async () => {
        await tab.result.current.login('a@example.com', 'pw')
      })

      expect(other.received).toEqual([{ type: 'signed-in' }])
    })
  })
})
