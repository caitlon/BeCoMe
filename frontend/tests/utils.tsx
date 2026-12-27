// A component rendered without its page needs the texts that the page would bring.
import '@/i18n/english/all'
import { createContext, ReactElement, ReactNode, useState } from 'react'
import { render, RenderOptions, screen } from '@testing-library/react'
import { MemoryRouter, MemoryRouterProps } from 'react-router'
import { I18nextProvider } from 'react-i18next'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import i18n from '@/i18n'
import { createQueryClient } from '@/lib/queryClient'
import { User } from '@/types/api'
import { createUser } from '@tests/factories/user'

/**
 * Fresh client per render: a shared client would leak cached data between
 * tests. Retries are off so error paths fail fast instead of timing out.
 */
const createTestQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: Infinity },
      mutations: createQueryClient().getDefaultOptions().mutations,
    },
  })

/**
 * Mock AuthContext value for testing.
 * Allows controlling auth state in component tests.
 */
export interface MockAuthContextValue {
  user: User | null;
  status: 'loading' | 'authenticated' | 'unauthenticated' | 'serviceUnavailable';
  isLoading: boolean;
  isAuthenticated: boolean;
  isServiceUnavailable: boolean;
  failedChecks: number;
  failedOffline: boolean;
  login: ReturnType<typeof import('vitest').vi.fn>;
  logout: ReturnType<typeof import('vitest').vi.fn>;
  refreshUser: ReturnType<typeof import('vitest').vi.fn>;
  setCurrentUser: ReturnType<typeof import('vitest').vi.fn>;
}

/**
 * Extended render options for testing.
 */
export interface CustomRenderOptions extends Omit<RenderOptions, 'wrapper'> {
  readonly initialEntries?: MemoryRouterProps['initialEntries'];
  readonly wrapper?: RenderOptions['wrapper'];
}

/**
 * Creates the provider tree, on custom router initial entries when given.
 */
function createWrapper(initialEntries?: MemoryRouterProps['initialEntries']) {
  return function Wrapper({ children }: { children: ReactNode }) {
    const [queryClient] = useState(createTestQueryClient)
    return (
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={initialEntries}>
          <I18nextProvider i18n={i18n}>
            {children}
          </I18nextProvider>
        </MemoryRouter>
      </QueryClientProvider>
    )
  }
}

/**
 * Custom render function with providers.
 * Use initialEntries to set the initial route.
 */
const customRender = (
  ui: ReactElement,
  options?: CustomRenderOptions
) => {
  const { initialEntries, ...renderOptions } = options ?? {}
  const wrapper = renderOptions.wrapper ?? createWrapper(initialEntries)
  return render(ui, { wrapper, ...renderOptions })
}

/**
 * Filters out framer-motion props from a component's props.
 * Used in framer-motion mocks to prevent React warnings about unknown DOM props.
 * Preserves all non-motion props including aria-*, data-*, etc.
 */
export const filterMotionProps = (props: Record<string, unknown>) => {
  const motionProps = new Set(['initial', 'animate', 'exit', 'variants', 'transition', 'whileHover', 'whileTap', 'whileInView', 'viewport', 'custom', 'layout', 'layoutId', 'onAnimationComplete']);
  const filtered: Record<string, unknown> = {};
  for (const key of Object.keys(props)) {
    if (!motionProps.has(key)) {
      filtered[key] = props[key];
    }
  }
  return filtered;
};

/**
 * Shared framer-motion mock factory.
 * Usage: vi.mock('framer-motion', () => framerMotionMock);
 *
 * Covers all motion elements used across the app:
 * div, section, nav, span, li, h1, h2, p, polygon, circle, line.
 */
const makeMotionComponent = (Tag: keyof React.JSX.IntrinsicElements) => {
  const Component = ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => {
    const filtered = filterMotionProps(props);
    return <Tag {...filtered}>{children}</Tag>;
  };
  Component.displayName = `motion.${Tag}`;
  return Component;
};

const makeMotionVoidComponent = (Tag: keyof React.JSX.IntrinsicElements) => {
  const Component = (props: Record<string, unknown>) => {
    const filtered = filterMotionProps(props);
    return <Tag {...filtered} />;
  };
  Component.displayName = `motion.${Tag}`;
  return Component;
};

export const framerMotionMock = {
  m: {
    div: makeMotionComponent('div'),
    section: makeMotionComponent('section'),
    nav: makeMotionComponent('nav'),
    span: makeMotionComponent('span'),
    li: makeMotionComponent('li'),
    h1: makeMotionComponent('h1'),
    h2: makeMotionComponent('h2'),
    p: makeMotionComponent('p'),
    polygon: makeMotionVoidComponent('polygon'),
    circle: makeMotionVoidComponent('circle'),
    line: makeMotionVoidComponent('line'),
  },
  AnimatePresence: ({ children }: React.PropsWithChildren<object>) => <>{children}</>,
  LazyMotion: ({ children }: React.PropsWithChildren<object>) => <>{children}</>,
  MotionConfig: ({ children }: React.PropsWithChildren<object>) => <>{children}</>,
  PresenceContext: createContext(null),
  useReducedMotion: () => false,
};

/**
 * Shared mock for unauthenticated AuthContext.
 * Usage: vi.mock('@/contexts/AuthContext', () => unauthenticatedAuthMock);
 */
export const unauthenticatedAuthMock = {
  registerSignOutListener: () => () => {},
  registerSignInListener: () => () => {},
  useAuth: () => ({
    user: null,
    status: 'unauthenticated' as const,
    isLoading: false,
    isAuthenticated: false,
    isServiceUnavailable: false,
    failedChecks: 0,
    failedOffline: false,
    login: () => Promise.resolve(),
    logout: () => Promise.resolve(),
    refreshUser: () => Promise.resolve(true),
    setCurrentUser: () => {},
  }),
};

/**
 * The same mock with a signed-in user.
 * Usage: vi.mock('@/contexts/AuthContext', async () => (await import('@tests/utils')).authenticatedAuthMock());
 */
export function authenticatedAuthMock(user: User = createUser()) {
  return {
    ...unauthenticatedAuthMock,
    useAuth: () => ({
      ...unauthenticatedAuthMock.useAuth(),
      user,
      status: 'authenticated' as const,
      isAuthenticated: true,
    }),
  };
}

/**
 * Assert that all given IDs exist as elements in the container.
 * Shared between Documentation and FAQ tests.
 */
export function expectSectionIds(container: HTMLElement, ids: string[]) {
  for (const id of ids) {
    expect(container.querySelector(`#${id}`)).toBeInTheDocument();
  }
}

/**
 * Find all links pointing to github.com on the current page.
 * Returns matching link elements for further assertions.
 */
export function getGithubLinks() {
  return screen.getAllByRole('link').filter((link) => {
    const href = link.getAttribute('href');
    if (!href) return false;
    try {
      return new URL(href).hostname === 'github.com';
    } catch {
      return false;
    }
  });
}

export * from '@testing-library/react'
export { customRender as render }
