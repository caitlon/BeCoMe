import { ReactNode } from 'react'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import { AuthProvider } from '@/contexts/AuthContext'
import i18n from '@/i18n'
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel'

export const AUTH_CHANNEL = 'become-auth'

const createQueryClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

export function AuthTestProviders({
  children,
  queryClient = createQueryClient(),
}: {
  readonly children: ReactNode
  readonly queryClient?: QueryClient
}) {
  return (
    <QueryClientProvider client={queryClient}>
      <I18nextProvider i18n={i18n}>
        <AuthProvider>{children}</AuthProvider>
      </I18nextProvider>
    </QueryClientProvider>
  )
}

// One "tab" is one AuthProvider with a query cache of its own, as in a real browser.
export function mountTab<T>(useHook: () => T) {
  const queryClient = createQueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <AuthTestProviders queryClient={queryClient}>{children}</AuthTestProviders>
  )
  return { ...renderHook(useHook, { wrapper }), queryClient }
}

// A bare channel standing in for another tab: what it posts reaches the tab under test, and
// what the tab posts lands in `received`.
export function otherTab() {
  const channel = new FakeBroadcastChannel(AUTH_CHANNEL)
  const received: unknown[] = []
  channel.onmessage = (event) => received.push(event.data)
  return { channel, received }
}
