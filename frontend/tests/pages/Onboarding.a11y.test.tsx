import { describe, it, expect, vi } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import Onboarding from '@/pages/Onboarding';

const { mockPathname } = vi.hoisted(() => ({
  mockPathname: { value: '/onboarding' },
}));

vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useNavigate: () => vi.fn(),
    useLocation: () => ({ pathname: mockPathname.value, search: '', hash: '', state: null, key: 'default' }),
  };
});

vi.mock('framer-motion', () => framerMotionMock);

describe('Onboarding - Accessibility', () => {
  it('step nav has aria-label for step navigation', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const stepNav = screen.getByRole('navigation', { name: /step navigation|navigace kroků/i });
    expect(stepNav).toBeInTheDocument();
  });

  it('current step dot has aria-current="step"', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const currentDot = screen.getByRole('button', { name: /go to step 1/i });
    expect(currentDot).toHaveAttribute('aria-current', 'step');
  });

  it('non-current step dots do not have aria-current', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const otherDot = screen.getByRole('button', { name: /go to step 2/i });
    expect(otherDot).not.toHaveAttribute('aria-current');
  });

  it('each step dot has aria-label with step number', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    for (let i = 1; i <= 6; i++) {
      const dot = screen.getByRole('button', { name: new RegExp(`go to step ${i}`, 'i') });
      expect(dot).toBeInTheDocument();
    }
  });

  it('main content area has id="main-content"', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const main = screen.getByRole('main');
    expect(main).toHaveAttribute('id', 'main-content');
  });

  it('useDocumentTitle sets correct title', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(document.title).toContain('BeCoMe');
  });

  it('step dots are wrapped in nav element', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const stepNav = screen.getByRole('navigation', { name: /step navigation|navigace kroků/i });
    const dots = within(stepNav).getAllByRole('button', { name: /go to step/i });
    expect(dots).toHaveLength(6);
  });

  it('every step has one heading of the first level', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    const names = [];

    for (let step = 1; step <= 6; step++) {
      await user.click(screen.getByRole('button', { name: `Go to step ${step}` }));
      const headings = screen.getAllByRole('heading', { level: 1 });
      expect(headings).toHaveLength(1);
      names.push(headings[0].textContent);
    }

    expect(names).toEqual([
      'Welcome to BeCoMe',
      ...Array(4).fill('Product tour'),
      "You're Ready!",
    ]);
  });

  it('holds both bars in named landmarks', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const progress = screen.getByRole('region', { name: 'Tour progress' });
    expect(within(progress).getByRole('progressbar')).toBeInTheDocument();
    const steps = screen.getByRole('navigation', { name: 'Step navigation' });
    expect(within(steps).getByRole('button', { name: 'Previous' })).toBeInTheDocument();
    expect(within(steps).getByRole('button', { name: 'Get Started' })).toBeInTheDocument();
  });
});
