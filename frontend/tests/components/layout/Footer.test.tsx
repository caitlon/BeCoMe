import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen } from '@testing-library/react';
import { render, authenticatedAuthMock, unauthenticatedAuthMock } from '@tests/utils';
import { Footer } from '@/components/layout/Footer';
import * as AuthContext from '@/contexts/AuthContext';

vi.mock('@/contexts/AuthContext', () => ({ useAuth: vi.fn() }));

describe('Footer', () => {
  beforeEach(() => {
    vi.mocked(AuthContext.useAuth).mockImplementation(unauthenticatedAuthMock.useAuth);
  });

  it('renders brand link to /', () => {
    render(<Footer />);

    const brandLink = screen.getByRole('link', { name: 'BeCoMe' });
    expect(brandLink).toHaveAttribute('href', '/');
  });

  it('titles its four parts with headings of level 2', () => {
    render(<Footer />);

    expect(screen.getAllByRole('heading').map((heading) => heading.tagName)).toEqual(['H2', 'H2', 'H2', 'H2']);
  });

  it('renders product links', () => {
    render(<Footer />);

    expect(screen.getByRole('link', { name: /create account/i })).toHaveAttribute('href', '/register');
    expect(screen.getByRole('link', { name: /sign in/i })).toHaveAttribute('href', '/login');
    expect(screen.getByRole('link', { name: /about/i })).toHaveAttribute('href', '/about');
  });

  it('renders resource links', () => {
    render(<Footer />);

    expect(screen.getByRole('link', { name: /documentation/i })).toHaveAttribute('href', '/docs');
    expect(screen.getByRole('link', { name: /faq/i })).toHaveAttribute('href', '/faq');
    expect(screen.getByRole('link', { name: /privacy/i })).toHaveAttribute('href', '/privacy');
    expect(screen.getByRole('link', { name: /terms/i })).toHaveAttribute('href', '/terms');
  });

  it('opens only external links in a new tab, and says so in their names', () => {
    render(<Footer />);

    const links = screen.getAllByRole('link');
    const external = links.filter((link) => link.getAttribute('href')?.startsWith('https://'));
    expect(external).toHaveLength(4);
    for (const link of external) {
      expect(link).toHaveAttribute('target', '_blank');
      expect(link).toHaveAttribute('rel', 'noopener noreferrer');
      expect(link).toHaveAccessibleName(/, opens in new tab$/i);
    }
    for (const link of links.filter((candidate) => !external.includes(candidate))) {
      expect(link).not.toHaveAttribute('target');
      expect(link).not.toHaveAccessibleName(/opens in new tab/i);
    }
  });

  it('displays copyright with current year', () => {
    render(<Footer />);

    const year = new Date().getFullYear().toString();
    expect(
      screen.getByText((_, element) => element?.tagName === 'P' && element.textContent?.startsWith(`© ${year} `) === true)
    ).toBeInTheDocument();
  });

  it('offers the way to the projects, not sign-in, to a signed-in user', () => {
    vi.mocked(AuthContext.useAuth).mockReturnValue(authenticatedAuthMock().useAuth());
    render(<Footer />);

    expect(screen.getByRole('link', { name: /go to projects/i })).toHaveAttribute('href', '/projects');
    expect(screen.queryByRole('link', { name: /sign in/i })).not.toBeInTheDocument();
  });
});
