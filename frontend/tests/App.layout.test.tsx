import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { lazy, type ComponentType, type ReactNode } from 'react';
import { Link } from 'react-router';
import { createUser } from '@tests/factories/user';
import { deferred } from '@tests/support/deferred';
import { settleImports } from '@tests/support/lazy-chunk';
import { framerMotionMock } from '@tests/utils';
import App from '@/App';
import { toast } from '@/hooks/use-toast';

// The real router, routes and navbar around stand-in pages.
const page = vi.hoisted(() => (name: string) => ({
  default: () => <main id="main-content" tabIndex={-1}>{name} page</main>,
}));
vi.mock('@/pages/Landing', () => page('landing'));
vi.mock('@/pages/About', () => page('about'));
vi.mock('@/pages/Login', () => page('login'));
vi.mock('@/pages/Register', () => page('register'));
// A test can put a page of its own here, such as one that is still loading.
const projects = vi.hoisted(() => ({ Page: null as ComponentType | null }));
vi.mock('@/pages/Projects', () => {
  const { default: LoadedPage } = page('projects');
  return {
    default: function ProjectsStandIn() {
      const Page = projects.Page ?? LoadedPage;
      return <Page />;
    },
  };
});

const auth = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
vi.mock('@/contexts/AuthContext', () => ({
  AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useAuth: () => auth.current,
}));
vi.mock('framer-motion', () => framerMotionMock);
const reporting = vi.hoisted(() => ({ reportError: vi.fn(), startErrorReporting: vi.fn() }));
vi.mock('@/lib/error-reporting', () => reporting);

const session = (status: 'loading' | 'authenticated' | 'unauthenticated' | 'serviceUnavailable') => ({
  isLoading: status === 'loading',
  isAuthenticated: status === 'authenticated',
  isServiceUnavailable: status === 'serviceUnavailable',
  user: status === 'authenticated' ? createUser({ first_name: 'John', last_name: 'Doe' }) : null,
  refreshUser: vi.fn(),
  logout: vi.fn(),
});

async function openAt(path: string) {
  window.history.replaceState(null, '', path);
  const view = render(<App />);
  await settleImports();
  return { user: userEvent.setup(), ...view };
}

/** Tells the router what the browser tells it on Back and Forward: a new address and a popstate. */
async function browserGoesTo(path: string) {
  act(() => {
    window.history.replaceState(null, '', path);
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await settleImports();
}

const navbar = () => screen.getByRole('navigation', { name: 'Main navigation' });
const onPage = (name: string) => expect(screen.getByRole('main')).toHaveTextContent(`${name} page`);

describe('the navbar across navigations', () => {
  beforeEach(() => {
    auth.current = session('authenticated');
  });

  afterEach(() => {
    projects.Page = null;
    vi.unstubAllGlobals();
    window.history.replaceState(null, '', '/');
  });

  it('stays the same element between public pages and pages behind the login', async () => {
    const { user } = await openAt('/');
    const first = navbar();

    await user.click(screen.getByRole('link', { name: 'About' }));
    await settleImports();
    onPage('about');
    expect(navbar()).toBe(first);

    await user.click(screen.getByRole('link', { name: 'Projects' }));
    await settleImports();
    onPage('projects');
    expect(navbar()).toBe(first);

    await browserGoesTo('/about');
    onPage('about');
    expect(navbar()).toBe(first);
  });

  it('stays the same element on the way to the sign-in form', async () => {
    auth.current = session('unauthenticated');
    const { user } = await openAt('/');
    const first = navbar();

    await user.click(screen.getByRole('link', { name: 'Sign In' }));
    await settleImports();

    onPage('login');
    expect(navbar()).toBe(first);
  });

  // GuestRoute sends a signed-in user from the sign-in form to the projects.
  it.each([
    ['Back', '/', 'landing'],
    ['a redirect', '/login', 'projects'],
  ])('closes the mobile menu on %s', async (_how, path, arrival) => {
    const { user } = await openAt('/about');
    await user.click(screen.getByRole('button', { name: 'Open menu' }));
    expect(screen.getByRole('region', { name: 'Mobile navigation' })).toBeInTheDocument();

    await browserGoesTo(path);

    onPage(arrival);
    expect(screen.queryByRole('region', { name: 'Mobile navigation' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open menu' })).toHaveAttribute('aria-expanded', 'false');
  });

  it('closes the mobile menu on the logo link', async () => {
    const { user } = await openAt('/about');
    await user.click(screen.getByRole('button', { name: 'Open menu' }));

    await user.click(screen.getByRole('link', { name: 'BeCoMe' }));
    await settleImports();

    onPage('landing');
    expect(screen.queryByRole('region', { name: 'Mobile navigation' })).not.toBeInTheDocument();
  });

  it('closes the profile menu on Back and leaves the focus on the new page', async () => {
    const { user } = await openAt('/about');
    await user.click(screen.getByRole('button', { name: /John Doe/ }));
    expect(screen.getByRole('menuitem', { name: 'Profile' })).toBeInTheDocument();

    await browserGoesTo('/');

    onPage('landing');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.getByRole('main')).toHaveFocus();
    expect(document.body.style.pointerEvents).not.toBe('none');
  });

  it('starts a new page without the scrolled look', async () => {
    const { user } = await openAt('/about');
    vi.stubGlobal('scrollY', 50);
    act(() => {
      window.dispatchEvent(new Event('scroll'));
    });
    expect(navbar()).toHaveClass('shadow-sm');

    await user.click(screen.getByRole('link', { name: 'BeCoMe' }));
    await settleImports();

    onPage('landing');
    expect(navbar()).not.toHaveClass('shadow-sm');
  });

  // The form is gone and the projects are still loading. Nothing takes the focus meanwhile: it
  // falls to the document with the form and goes to the projects when they arrive.
  it.each(['login', 'register'])(
    'gives way to the loading screen while the %s page moves on to the projects',
    async (form) => {
      auth.current = session('unauthenticated');
      const { rerender } = await openAt(`/${form}`);
      onPage(form);
      expect(navbar()).toBeInTheDocument();
      screen.getByRole('main').focus();
      let deliverProjects = () => {};
      const delivered = new Promise<void>((resolve) => {
        deliverProjects = resolve;
      });
      projects.Page = lazy(() => delivered.then(() => page('projects')));

      auth.current = session('authenticated');
      rerender(<App />);
      await settleImports();
      expect(window.location.pathname).toBe('/projects');
      expect(screen.getByRole('status', { name: 'Loading' })).toBeInTheDocument();
      expect(screen.getByRole('main')).toHaveAttribute('id', 'main-content');
      expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
      expect(document.body).toHaveFocus();
      deliverProjects();
      await settleImports();

      onPage('projects');
      expect(screen.queryByRole('status', { name: 'Loading' })).not.toBeInTheDocument();
      expect(screen.getByRole('main')).toHaveFocus();
      expect(navbar()).toBeInTheDocument();
    }
  );

  it.each(['loading', 'serviceUnavailable'] as const)(
    'comes with the page behind the login, not with the screen before it (%s)',
    async (status) => {
      auth.current = session(status);
      const { rerender } = await openAt('/projects');
      expect(screen.queryByRole('navigation')).not.toBeInTheDocument();

      auth.current = session('authenticated');
      rerender(<App />);
      await settleImports();

      onPage('projects');
      expect(navbar()).toBeInTheDocument();
    }
  );
});

describe('the error tracker', () => {
  beforeEach(() => {
    reporting.startErrorReporting.mockClear();
  });

  afterEach(() => {
    projects.Page = null;
    window.history.replaceState(null, '', '/');
  });

  it('starts only once the first page is there, after its guard and its chunk', async () => {
    auth.current = session('loading');
    const chunk = deferred<{ default: ComponentType }>();
    projects.Page = lazy(() => chunk.promise);
    const { rerender } = await openAt('/projects');
    expect(reporting.startErrorReporting).not.toHaveBeenCalled();

    auth.current = session('authenticated');
    rerender(<App />);
    await settleImports();
    expect(reporting.startErrorReporting).not.toHaveBeenCalled();

    await act(async () => chunk.resolve(page('projects')));
    onPage('projects');
    expect(reporting.startErrorReporting).toHaveBeenCalledTimes(1);
  });
});

describe('a toast', () => {
  afterEach(() => {
    window.history.replaceState(null, '', '/');
  });

  // A page words its answer with a link of the router, and the toast may be what shows it.
  it('takes a link of the router, and the link leads there', async () => {
    auth.current = session('unauthenticated');
    const { user } = await openAt('/about');
    let shown!: ReturnType<typeof toast>;
    act(() => {
      shown = toast({ description: <Link to="/register">Start over</Link>, variant: 'destructive' });
    });

    await user.click(screen.getByRole('link', { name: 'Start over' }));
    await settleImports();

    onPage('register');
    act(() => shown.dismiss());
  });
});
