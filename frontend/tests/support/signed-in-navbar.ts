import { vi } from 'vitest';
import { createUser } from '@tests/factories/user';

export const mockUser = createUser({ first_name: 'John', last_name: 'Doe' });
export const mockLogout = vi.fn();
export const mockPathname = { value: '/' };

export const navbarAuthMock = {
  useAuth: () => ({ user: mockUser, isLoading: false, isAuthenticated: true, logout: mockLogout }),
};

/** react-router with `useLocation` following `mockPathname`. */
export async function navbarRouterMock() {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useLocation: () => ({ pathname: mockPathname.value, search: '', hash: '', state: null, key: 'default' }),
  };
}
