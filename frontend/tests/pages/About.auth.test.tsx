import { describe, it, expect, vi } from 'vitest';
import { screen, within } from '@testing-library/react';
import { render, framerMotionMock } from '@tests/utils';
import About from '@/pages/About';

vi.mock('@/contexts/AuthContext', async () => (await import('@tests/utils')).authenticatedAuthMock());

vi.mock('framer-motion', () => framerMotionMock);

describe('About - Authenticated', () => {
  it('shows one "Go to Projects" link to /projects and no "Create Account" link', () => {
    render(<About />);

    expect(screen.queryByRole('link', { name: 'Create Account' })).not.toBeInTheDocument();
    const main = within(screen.getByRole('main'));
    expect(main.getByRole('link', { name: 'Go to Projects' })).toHaveAttribute('href', '/projects');
    // Call to action and footer
    expect(screen.getAllByRole('link', { name: 'Go to Projects' })).toHaveLength(2);
  });
});
