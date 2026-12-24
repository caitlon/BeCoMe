import { describe, it, expect, vi, onTestFinished } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { AppLayout } from '@/components/layout/AppLayout';

const auth = vi.hoisted(() => ({ isAuthenticated: false, isLoading: false }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('@/components/layout/Navbar', () => ({ Navbar: () => <nav /> }));

// The guards are the real ones: ProtectedRoute sends a visitor to the sign-in form, GuestRoute
// sends a signed-in user to the projects.
describe('AppLayout', () => {
  it.each([
    { guard: undefined, isAuthenticated: false, shown: 'page' },
    { guard: undefined, isAuthenticated: true, shown: 'page' },
    { guard: 'session', isAuthenticated: false, shown: 'sign-in form' },
    { guard: 'session', isAuthenticated: true, shown: 'page' },
    { guard: 'guest', isAuthenticated: false, shown: 'page' },
    { guard: 'guest', isAuthenticated: true, shown: 'projects' },
  ] as const)(
    'guard $guard, signed in $isAuthenticated: $shown',
    ({ guard, isAuthenticated, shown }) => {
      auth.isAuthenticated = isAuthenticated;

      render(
        <MemoryRouter>
          <Routes>
            <Route element={<AppLayout guard={guard} />}>
              <Route path="/" element={<p>page</p>} />
            </Route>
            <Route path="/login" element={<p>sign-in form</p>} />
            <Route path="/projects" element={<p>projects</p>} />
          </Routes>
        </MemoryRouter>
      );

      expect(screen.getByRole('paragraph')).toHaveTextContent(shown);
      expect(screen.queryAllByRole('navigation')).toHaveLength(shown === 'page' ? 1 : 0);
    }
  );

  it.each(['session', 'guest'] as const)(
    'guard %s during the session check: the navbar comes and goes with the page',
    (guard) => {
      Object.assign(auth, { isAuthenticated: false, isLoading: true });
      onTestFinished(() => void Object.assign(auth, { isLoading: false }));

      render(
        <MemoryRouter>
          <Routes>
            <Route element={<AppLayout guard={guard} />}>
              <Route path="/" element={<p>page</p>} />
            </Route>
          </Routes>
        </MemoryRouter>
      );

      // ProtectedRoute waits for the session check, GuestRoute shows its form meanwhile.
      const pages = guard === 'guest' ? 1 : 0;
      expect(screen.queryAllByText('page')).toHaveLength(pages);
      expect(screen.queryAllByRole('navigation')).toHaveLength(pages);
    }
  );
});
