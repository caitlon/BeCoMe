import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { AppLayout } from '@/components/layout/AppLayout';

const auth = vi.hoisted(() => ({ isAuthenticated: false }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('@/components/layout/Navbar', () => ({ Navbar: () => <nav /> }));

// ProtectedRoute lets its page through when somebody is signed in, GuestRoute when nobody is.
describe('AppLayout', () => {
  it.each([
    { guard: undefined, isAuthenticated: false, navbar: true },
    { guard: undefined, isAuthenticated: true, navbar: true },
    { guard: 'session', isAuthenticated: false, navbar: false },
    { guard: 'session', isAuthenticated: true, navbar: true },
    { guard: 'guest', isAuthenticated: false, navbar: true },
    { guard: 'guest', isAuthenticated: true, navbar: false },
  ] as const)(
    'guard $guard, signed in $isAuthenticated: navbar $navbar, and the route below it either way',
    ({ guard, isAuthenticated, navbar }) => {
      auth.isAuthenticated = isAuthenticated;

      render(
        <MemoryRouter>
          <Routes>
            <Route element={<AppLayout guard={guard} />}>
              <Route path="/" element={<p>page</p>} />
            </Route>
          </Routes>
        </MemoryRouter>
      );

      expect(screen.queryAllByRole('navigation')).toHaveLength(navbar ? 1 : 0);
      expect(screen.getByText('page')).toBeInTheDocument();
    }
  );
});
