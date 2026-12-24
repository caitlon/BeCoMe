import { ReactNode } from 'react'
import { renderHook, act, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import { AuthProvider, useAuth } from '@/contexts/AuthContext'
import { api } from '@/lib/api'
import i18n from '@/i18n'
import type { User } from '@/types/api'
import { createUser } from '@tests/factories/user'
import { deferred } from '@tests/support/deferred'
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel'

const accountA = createUser({ id: 'a' })
const accountB = createUser({ id: 'b' })

function answerFor(body: unknown, token: string): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'X-CSRF-Token': token } })
}

// The provider and the client are the real ones here; only the network is not.
describe('AuthContext and an answer of the session before', () => {
  const send = vi.fn<(path: string, init: RequestInit) => Promise<Response>>()

  beforeEach(() => {
    send.mockReset()
    vi.stubGlobal('fetch', (input: string, init: RequestInit = {}) =>
      send(input.replace(/^.*\/api\/v1/, ''), init)
    )
    FakeBroadcastChannel.reset()
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function mountTab() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>
        <I18nextProvider i18n={i18n}>
          <AuthProvider>{children}</AuthProvider>
        </I18nextProvider>
      </QueryClientProvider>
    )
    return renderHook(() => useAuth(), { wrapper })
  }

  async function tokenOfNextProfileSave(user: User): Promise<string | undefined> {
    send.mockResolvedValueOnce(answerFor(user, ''))
    await api.updateCurrentUser({ first_name: 'New' })
    const [path, init] = send.mock.lastCall!
    expect(path).toBe('/users/me')
    return (init.headers as Record<string, string>)['X-CSRF-Token']
  }

  it('saves with the token of the account that signed in, when the old check answers last', async () => {
    const oldProbe = deferred<Response>()
    send.mockReturnValueOnce(oldProbe.promise)
    const { result } = mountTab()
    send
      .mockResolvedValueOnce(answerFor({ access_token: 't', token_type: 'bearer', user: accountB }, 'token-b'))
      .mockResolvedValueOnce(answerFor(accountB, 'token-b'))
    await act(() => result.current.login('b@example.com', 'pass'))

    await act(async () => oldProbe.resolve(answerFor(accountA, 'token-a')))

    expect(result.current.user?.id).toBe('b')
    expect(await tokenOfNextProfileSave(accountB)).toBe('token-b')
  })

  it('saves with the token of the account that signed in in another tab', async () => {
    send.mockResolvedValueOnce(answerFor(accountA, 'token-a'))
    const { result } = mountTab()
    await waitFor(() => expect(result.current.user?.id).toBe('a'))
    const oldProbe = deferred<Response>()
    send.mockReturnValueOnce(oldProbe.promise).mockResolvedValueOnce(answerFor(accountB, 'token-b'))
    act(() => void result.current.refreshUser())

    await act(async () => new FakeBroadcastChannel('become-auth').postMessage({ type: 'signed-in' }))
    await waitFor(() => expect(result.current.user?.id).toBe('b'))
    await act(async () => oldProbe.resolve(answerFor(accountA, 'token-a')))

    expect(result.current.user?.id).toBe('b')
    expect(await tokenOfNextProfileSave(accountB)).toBe('token-b')
  })

  it('keeps its token when the old check answers after a sign-out in another tab', async () => {
    send.mockResolvedValueOnce(answerFor(accountA, 'token-a'))
    const { result } = mountTab()
    await waitFor(() => expect(result.current.user?.id).toBe('a'))
    const oldProbe = deferred<Response>()
    send.mockReturnValueOnce(oldProbe.promise)
    act(() => void result.current.refreshUser())

    await act(async () => new FakeBroadcastChannel('become-auth').postMessage({ type: 'signed-out' }))
    await act(async () => oldProbe.resolve(answerFor(accountA, 'token-late')))

    expect(result.current.status).toBe('unauthenticated')
    expect(await tokenOfNextProfileSave(accountA)).toBe('token-a')
  })
})
