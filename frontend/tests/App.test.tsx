import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import * as AuthContext from '@/contexts/AuthContext';

// Hoisted route control for BrowserRouter → MemoryRouter replacement
const routeRef = vi.hoisted(() => ({ value: '/' }));

// --- Mocks ---

// 1. Replace BrowserRouter with MemoryRouter for route control
vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>();
  return {
    ...actual,
    BrowserRouter: ({ children }: { children: ReactNode }) => (
      <actual.MemoryRouter initialEntries={[routeRef.value]}>
        {children}
      </actual.MemoryRouter>
    ),
  };
});

// 2. Mock all 15 lazy-loaded pages as synchronous stubs
vi.mock('@/pages/Landing', () => ({ default: () => <div data-testid="landing" /> }));
vi.mock('@/pages/Login', () => ({ default: () => <div data-testid="login" /> }));
vi.mock('@/pages/Register', () => ({ default: () => <div data-testid="register" /> }));
vi.mock('@/pages/ForgotPassword', () => ({
  default: () => <div data-testid="forgot-password" />,
}));
vi.mock('@/pages/ResetPassword', () => ({
  default: () => <div data-testid="reset-password" />,
}));
vi.mock('@/pages/VerifyEmail', () => ({
  default: () => <div data-testid="verify-email" />,
}));
vi.mock('@/pages/Projects', () => ({ default: () => <div data-testid="projects" /> }));
vi.mock('@/pages/ProjectDetail', () => ({ default: () => <div data-testid="project-detail" /> }));
vi.mock('@/pages/Profile', () => ({ default: () => <div data-testid="profile" /> }));
vi.mock('@/pages/CaseStudies', () => ({ default: () => <div data-testid="case-studies" /> }));
vi.mock('@/pages/CaseStudy', () => ({ default: () => <div data-testid="case-study" /> }));
vi.mock('@/pages/About', () => ({ default: () => <div data-testid="about" /> }));
vi.mock('@/pages/Documentation', () => ({ default: () => <div data-testid="documentation" /> }));
vi.mock('@/pages/FAQ', () => ({ default: () => <div data-testid="faq" /> }));
vi.mock('@/pages/Privacy', () => ({ default: () => <div data-testid="privacy" /> }));
vi.mock('@/pages/Terms', () => ({ default: () => <div data-testid="terms" /> }));
vi.mock('@/pages/Onboarding', () => ({ default: () => <div data-testid="onboarding" /> }));
vi.mock('@/pages/NotFound', () => ({ default: () => <div data-testid="not-found" /> }));

// 3. Mock AuthContext: passthrough provider + controllable useAuth
vi.mock('@/contexts/AuthContext', () => ({
  AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useAuth: vi.fn(),
}));

// 4. Mock UI providers as no-ops
vi.mock('@/components/ui/toaster', () => ({ Toaster: () => null }));
vi.mock('@/components/ui/tooltip', () => ({
  TooltipProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock('@/components/RouteAnnouncer', () => ({ RouteAnnouncer: () => null }));
vi.mock('@/components/layout/Navbar', () => ({ Navbar: () => null }));

// 5. Mock i18next and lucide-react for PageLoader.
// Keep the real initReactI18next so the transitively-imported @/i18n singleton
// (pulled in via ErrorBoundary) still initialises; only stub useTranslation.
vi.mock('react-i18next', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-i18next')>();
  return {
    ...actual,
    useTranslation: () => ({ t: (key: string) => key }),
  };
});
vi.mock('lucide-react', () => ({ Loader2: () => null }));

import App from '@/App';

const mockUseAuth = vi.mocked(AuthContext.useAuth);

const unauthenticatedAuth = {
  status: 'unauthenticated' as const,
  isLoading: false,
  isAuthenticated: false,
  isServiceUnavailable: false,
  user: null,
  login: vi.fn(),
  logout: vi.fn(),
  refreshUser: vi.fn(),
  setCurrentUser: vi.fn(),
};

const authenticatedAuth = {
  status: 'authenticated' as const,
  isLoading: false,
  isAuthenticated: true,
  isServiceUnavailable: false,
  user: {
    id: '1',
    email: 'test@example.com',
    first_name: 'Test',
    last_name: null,
    photo_url: null,
    assistant_objection: false,
    created_at: '2024-01-01T00:00:00Z',
  },
  login: vi.fn(),
  logout: vi.fn(),
  refreshUser: vi.fn(),
  setCurrentUser: vi.fn(),
};

describe('App - public routes', () => {
  beforeEach(() => {
    routeRef.value = '/';
    mockUseAuth.mockReturnValue(unauthenticatedAuth);
  });

  it('renders Landing page at /', async () => {
    routeRef.value = '/';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('landing')).toBeInTheDocument();
    });
  });

  it('renders About page at /about', async () => {
    routeRef.value = '/about';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('about')).toBeInTheDocument();
    });
  });

  it('renders Login page at /login', async () => {
    routeRef.value = '/login';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('login')).toBeInTheDocument();
    });
  });

  it('renders Register page at /register', async () => {
    routeRef.value = '/register';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('register')).toBeInTheDocument();
    });
  });

  it('renders ForgotPassword page at /forgot-password', async () => {
    routeRef.value = '/forgot-password';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('forgot-password')).toBeInTheDocument();
    });
  });

  it('renders ResetPassword page at /reset-password', async () => {
    routeRef.value = '/reset-password';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('reset-password')).toBeInTheDocument();
    });
  });

  it('renders VerifyEmail page at /verify-email', async () => {
    routeRef.value = '/verify-email';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('verify-email')).toBeInTheDocument();
    });
  });

  it('renders Documentation page at /docs', async () => {
    routeRef.value = '/docs';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('documentation')).toBeInTheDocument();
    });
  });

  it('renders FAQ page at /faq', async () => {
    routeRef.value = '/faq';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('faq')).toBeInTheDocument();
    });
  });

  it('renders Privacy page at /privacy', async () => {
    routeRef.value = '/privacy';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('privacy')).toBeInTheDocument();
    });
  });

  it('renders Terms page at /terms', async () => {
    routeRef.value = '/terms';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('terms')).toBeInTheDocument();
    });
  });

  it('renders CaseStudies page at /case-studies', async () => {
    routeRef.value = '/case-studies';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('case-studies')).toBeInTheDocument();
    });
  });

  it('renders CaseStudy page at /case-study/:id', async () => {
    routeRef.value = '/case-study/1';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('case-study')).toBeInTheDocument();
    });
  });

  it('renders NotFound for unknown routes', async () => {
    routeRef.value = '/unknown-path';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('not-found')).toBeInTheDocument();
    });
  });
});

describe('App - protected routes', () => {
  it.each(['/projects', '/projects/1', '/profile', '/onboarding'])(
    'redirects %s to login when unauthenticated',
    async (path) => {
      mockUseAuth.mockReturnValue(unauthenticatedAuth);
      routeRef.value = path;
      render(<App />);

      expect(await screen.findByTestId('login')).toBeInTheDocument();
    }
  );

  it.each(['/login', '/register'])('redirects %s to the projects when authenticated', async (path) => {
    mockUseAuth.mockReturnValue(authenticatedAuth);
    routeRef.value = path;
    render(<App />);

    expect(await screen.findByTestId('projects')).toBeInTheDocument();
  });

  it('renders protected page when authenticated', async () => {
    mockUseAuth.mockReturnValue(authenticatedAuth);
    routeRef.value = '/projects';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('projects')).toBeInTheDocument();
    });
  });

  it('renders ProjectDetail when authenticated', async () => {
    mockUseAuth.mockReturnValue(authenticatedAuth);
    routeRef.value = '/projects/1';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('project-detail')).toBeInTheDocument();
    });
  });

  it('renders Profile when authenticated', async () => {
    mockUseAuth.mockReturnValue(authenticatedAuth);
    routeRef.value = '/profile';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('profile')).toBeInTheDocument();
    });
  });

  it('renders Onboarding when authenticated', async () => {
    mockUseAuth.mockReturnValue(authenticatedAuth);
    routeRef.value = '/onboarding';
    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('onboarding')).toBeInTheDocument();
    });
  });
});
