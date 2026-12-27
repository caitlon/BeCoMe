import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import { mockPathname } from '@tests/support/signed-in-navbar';
import { Navbar } from '@/components/layout/Navbar';

vi.mock('react-router', async () => (await import('@tests/support/signed-in-navbar')).navbarRouterMock());
vi.mock('@/contexts/AuthContext', async () => (await import('@tests/support/signed-in-navbar')).navbarAuthMock);
vi.mock('framer-motion', () => framerMotionMock);

describe('Navbar - Accessibility', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPathname.value = '/';
  });

  it('nav has aria-label for main navigation', () => {
    render(<Navbar />);

    const nav = screen.getByRole('navigation', { name: /main navigation|hlavní navigace/i });
    expect(nav).toBeInTheDocument();
  });

  it('About link has aria-current="page" when on /about', () => {
    mockPathname.value = '/about';
    render(<Navbar />);

    const aboutLink = screen.getByRole('link', { name: /about/i });
    expect(aboutLink).toHaveAttribute('aria-current', 'page');
  });

  it('About link has no aria-current when on /', () => {
    mockPathname.value = '/';
    render(<Navbar />);

    const aboutLink = screen.getByRole('link', { name: /about/i });
    expect(aboutLink).not.toHaveAttribute('aria-current');
  });

  it('Projects link has aria-current="page" when on /projects', () => {
    mockPathname.value = '/projects';
    render(<Navbar />);

    const projectsLink = screen.getByRole('link', { name: /projects/i });
    expect(projectsLink).toHaveAttribute('aria-current', 'page');
  });

  it('mobile menu button has aria-expanded="false" initially', () => {
    // Render at a small viewport (mobile menu button is xl:hidden)
    render(<Navbar />);

    const menuButton = screen.getByRole('button', { name: /open menu|otevřít menu/i });
    expect(menuButton).toHaveAttribute('aria-expanded', 'false');
  });

  it('mobile menu button has aria-expanded="true" after click', async () => {
    const user = userEvent.setup();
    render(<Navbar />);

    const menuButton = screen.getByRole('button', { name: /open menu|otevřít menu/i });
    await user.click(menuButton);

    expect(menuButton).toHaveAttribute('aria-expanded', 'true');
  });

  it('mobile menu button has aria-controls="mobile-menu"', () => {
    render(<Navbar />);

    const menuButton = screen.getByRole('button', { name: /open menu|otevřít menu/i });
    expect(menuButton).toHaveAttribute('aria-controls', 'mobile-menu');
  });

  it('Escape key closes mobile menu', async () => {
    const user = userEvent.setup();
    render(<Navbar />);

    const menuButton = screen.getByRole('button', { name: /open menu|otevřít menu/i });
    await user.click(menuButton);

    expect(menuButton).toHaveAttribute('aria-expanded', 'true');
    within(screen.getByRole('region', { name: /mobile/i })).getByRole('link', { name: /about/i }).focus();

    await user.keyboard('{Escape}');

    // After Escape, menu closes and focus returns to the toggle button
    expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    expect(menuButton).toHaveFocus();
  });

  it('marks the Escape that closed the menu as used', async () => {
    const user = userEvent.setup();
    render(<Navbar />);
    const menuButton = screen.getByRole('button', { name: /open menu|otevřít menu/i });
    await user.click(menuButton);

    const isUntouched = fireEvent.keyDown(document.body, { key: 'Escape' });

    expect(isUntouched).toBe(false);
    expect(menuButton).toHaveAttribute('aria-expanded', 'false');
  });

  it('leaves the Escape alone while the menu is closed', () => {
    render(<Navbar />);

    expect(fireEvent.keyDown(document.body, { key: 'Escape' })).toBe(true);
  });

  it('keeps the menu open when the Escape was already used', async () => {
    const user = userEvent.setup();
    render(<Navbar />);
    const menuButton = screen.getByRole('button', { name: /open menu|otevřít menu/i });
    await user.click(menuButton);
    const used = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    used.preventDefault();

    fireEvent(document.body, used);

    expect(menuButton).toHaveAttribute('aria-expanded', 'true');
  });
});
