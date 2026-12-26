import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import Onboarding from '@/pages/Onboarding';
import { slideVariants } from '@/pages/onboarding-utils';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

const { mockNavigate, mockPathname } = vi.hoisted(() => ({
  mockNavigate: vi.fn(),
  mockPathname: { value: '/onboarding' },
}));

vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
    useLocation: () => ({ pathname: mockPathname.value, search: '', hash: '', state: null, key: 'default' }),
  };
});

vi.mock('framer-motion', () => framerMotionMock);

describe('Onboarding', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPathname.value = '/onboarding';
  });

  it('renders first step (Welcome) on load', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
  });

  it('Previous button ignores a press on step 1', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    const prevButton = screen.getByRole('button', { name: /previous/i });
    expect(prevButton).toHaveAttribute('aria-disabled', 'true');

    // What a press handler throws reaches only the window.
    const onError = vi.fn();
    globalThis.addEventListener('error', onError);

    act(() => prevButton.focus());
    await user.keyboard('{Enter}');

    globalThis.removeEventListener('error', onError);
    expect(onError).not.toHaveBeenCalled();
    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
  });

  it('Next button advances to step 2', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const nextButton = screen.getByRole('button', { name: /get started/i });
    await user.click(nextButton);

    expect(screen.getByText('Create a Project')).toBeInTheDocument();
  });

  it('Previous button goes back from step 2 to step 1', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Go to step 2
    await user.click(screen.getByRole('button', { name: /get started/i }));
    expect(screen.getByText('Create a Project')).toBeInTheDocument();

    // Go back
    await user.click(screen.getByRole('button', { name: /previous/i }));
    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
  });

  // A browser drops the focus of a button that turns disabled, happy-dom does not.
  it('Previous button keeps the focus when it leads to step 1', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    await user.click(screen.getByRole('button', { name: /get started/i }));
    const prevButton = screen.getByRole('button', { name: /previous/i });
    expect(prevButton).not.toHaveAttribute('aria-disabled');

    act(() => prevButton.focus());
    await user.keyboard('{Enter}');

    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
    expect(prevButton).toHaveFocus();
    expect(prevButton).toBeEnabled();
  });

  it('the last step keeps the focus on the button that led to it', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    act(() => screen.getByRole('button', { name: /get started/i }).focus());

    await user.keyboard('{Enter}{Enter}{Enter}{Enter}{Enter}');

    expect(screen.getByRole('button', { name: 'Go to Projects' })).toHaveFocus();
  });

  it.each(['{ArrowRight}', '{ArrowLeft}'])('%s pressed on a control of the step keeps the focus on the page', async (arrow) => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    await user.click(screen.getByRole('button', { name: /go to step 3/i }));
    act(() => within(screen.getByRole('main')).getAllByRole('button')[0].focus());

    await user.keyboard(arrow);

    expect(screen.getByRole('main')).toHaveFocus();
    expect(screen.getByRole('main')).toHaveAttribute('tabindex', '-1');
  });

  it('an arrow pressed on the bar below the step moves no focus', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    const next = screen.getByRole('button', { name: /get started/i });
    act(() => next.focus());

    await user.keyboard('{ArrowRight}');

    expect(next).toHaveFocus();
  });

  it('starts a new step at the top of the page and leaves the first load where it is', async () => {
    const scrollTo = vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    expect(scrollTo).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: /get started/i }));

    expect(scrollTo).toHaveBeenCalledExactlyOnceWith(0, 0);
    scrollTo.mockRestore();
  });

  it('clicking step dot navigates to that step', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Click step dot 3 (Go to step 3)
    const stepDot3 = screen.getByRole('button', { name: /go to step 3/i });
    await user.click(stepDot3);

    expect(screen.getByText('Invite Experts')).toBeInTheDocument();
  });

  it('last step shows Finish instead of Next', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Navigate to last step (step 6) via step dots
    const lastStepDot = screen.getByRole('button', { name: /go to step 6/i });
    await user.click(lastStepDot);

    expect(screen.getByRole('button', { name: /go to projects/i })).toBeInTheDocument();
  });

  it('Finish navigates to /projects', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Go to last step
    await user.click(screen.getByRole('button', { name: /go to step 6/i }));

    // Click Finish
    await user.click(screen.getByRole('button', { name: /go to projects/i }));

    expect(mockNavigate).toHaveBeenCalledWith('/projects');
  });

  it('Skip navigates to /projects', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    const skipButton = screen.getByRole('button', { name: /skip/i });
    await user.click(skipButton);

    expect(mockNavigate).toHaveBeenCalledWith('/projects');
  });

  it('progress bar increases per step', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(screen.getByRole('progressbar', { name: /step 1 of 6/i })).toHaveAttribute('aria-valuetext', '17%');

    await user.click(screen.getByRole('button', { name: /get started/i }));

    expect(screen.getByRole('progressbar', { name: /step 2 of 6/i })).toHaveAttribute('aria-valuetext', '33%');
  });

  it('step counter label updates', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(screen.getByText('Step 1 of 6')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /go to step 4/i }));

    expect(screen.getByText('Step 4 of 6')).toBeInTheDocument();
  });

  it('renders progress bar element', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  it('renders Skip button', () => {
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(screen.getByRole('button', { name: /skip/i })).toBeInTheDocument();
  });
});

describe('Onboarding - Keyboard Navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPathname.value = '/onboarding';
  });

  it('ArrowRight advances to next step', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();

    await user.keyboard('{ArrowRight}');

    expect(screen.getByText('Create a Project')).toBeInTheDocument();
  });

  it('ArrowLeft goes to previous step', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Go to step 2 first
    await user.click(screen.getByRole('button', { name: /get started/i }));
    expect(screen.getByText('Create a Project')).toBeInTheDocument();

    await user.keyboard('{ArrowLeft}');

    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
  });

  it('ArrowLeft does nothing on first step', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    await user.keyboard('{ArrowLeft}');

    // Still on step 1
    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
  });

  it('ArrowRight does nothing on last step', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Go to last step
    await user.click(screen.getByRole('button', { name: /go to step 6/i }));

    await user.keyboard('{ArrowRight}');

    // Still on last step
    expect(screen.getByRole('button', { name: /go to projects/i })).toBeInTheDocument();
  });

  it('Escape navigates to /projects', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    await user.keyboard('{Escape}');

    expect(mockNavigate).toHaveBeenCalledWith('/projects');
  });

  it('keeps Escape in a field a person can type into', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    await user.click(screen.getByRole('button', { name: /go to step 4/i }));

    await user.click(screen.getAllByRole('spinbutton')[0]);
    await user.keyboard('{Escape}');

    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('keyboard events are ignored when focus is in an input', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Go to step 2 (StepCreateProject has inputs)
    await user.click(screen.getByRole('button', { name: /get started/i }));
    expect(screen.getByText('Create a Project')).toBeInTheDocument();

    // Focus an input and press ArrowRight
    const inputs = screen.getAllByRole('textbox');
    await user.click(inputs[0]);
    await user.keyboard('{ArrowRight}');

    // Should still be on step 2 (keyboard nav skipped)
    expect(screen.getByText('Create a Project')).toBeInTheDocument();

    // A click on a label puts the focus there too, and Escape still leaves the tour
    await user.click(screen.getByText('Project Name'));
    expect(inputs[0]).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(mockNavigate).toHaveBeenCalledWith('/projects');
  });

  it('an Escape that an open menu has used does not leave the tour', async () => {
    const user = userEvent.setup();
    render(
      <>
        <DropdownMenu defaultOpen>
          <DropdownMenuTrigger>Account</DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem>Profile</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Onboarding />
      </>,
      { initialEntries: ['/onboarding'] },
    );

    await user.keyboard('{Escape}');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();

    await user.keyboard('{Escape}');

    expect(mockNavigate).toHaveBeenCalledWith('/projects');
  });

  it.each([
    ['a menu', { role: 'menu' }],
    ['a dialog', { role: 'dialog' }],
    ['an alert dialog', { role: 'alertdialog' }],
  ])('an arrow pressed inside %s does not turn the step', async (_, layer) => {
    const user = userEvent.setup();
    render(
      <>
        <div {...layer}>
          <button type="button">Inside</button>
        </div>
        <Onboarding />
      </>,
      { initialEntries: ['/onboarding'] },
    );
    await user.click(screen.getByRole('button', { name: /go to step 2/i }));
    act(() => screen.getByRole('button', { name: 'Inside' }).focus());

    await user.keyboard('{ArrowRight}{ArrowLeft}{ArrowLeft}');

    expect(screen.getByText('Step 2 of 6')).toBeInTheDocument();
  });

  it('an arrow does not turn the step while the phone menu is open, wherever the focus is', async () => {
    const user = userEvent.setup();
    render(
      <>
        <div id="mobile-menu" />
        <Onboarding />
      </>,
      { initialEntries: ['/onboarding'] },
    );

    await user.keyboard('{ArrowRight}');

    expect(screen.getByText('Step 1 of 6')).toBeInTheDocument();
  });

  it.each(['Alt', 'Control', 'Meta', 'Shift'])('an arrow with %s is left to the browser', async (modifier) => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    await user.click(screen.getByRole('button', { name: /go to step 2/i }));

    await user.keyboard(`{${modifier}>}{ArrowLeft}{/${modifier}}`);

    expect(screen.getByText('Step 2 of 6')).toBeInTheDocument();
  });

  it('clicking step dot backward sets negative direction', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });

    // Go forward to step 3 via step dot
    await user.click(screen.getByRole('button', { name: /go to step 3/i }));
    expect(screen.getByText('Invite Experts')).toBeInTheDocument();

    // Go backward to step 1 via step dot
    await user.click(screen.getByRole('button', { name: /go to step 1/i }));
    expect(screen.getByText('Welcome to BeCoMe')).toBeInTheDocument();
  });
});

describe('Onboarding - Announcements', () => {
  it('says each new step once, in a region that stays, and nothing on the first load', async () => {
    const user = userEvent.setup();
    render(<Onboarding />, { initialEntries: ['/onboarding'] });
    const region = screen.getByRole('status');
    expect(region).toBeEmptyDOMElement();
    const said: string[] = [];
    const watch = new MutationObserver(() => said.push(region.textContent ?? ''));
    watch.observe(region, { childList: true, characterData: true, subtree: true });

    for (const name of [/get started/i, /previous/i, /get started/i]) {
      await user.click(screen.getByRole('button', { name }));
    }

    expect(screen.getByRole('status')).toBe(region);
    await vi.waitFor(() =>
      expect(said).toEqual([
        'Step 2 of 6: Create a Project',
        'Step 1 of 6: Welcome to BeCoMe',
        'Step 2 of 6: Create a Project',
      ]),
    );
    watch.disconnect();
  });
});

describe('slideVariants', () => {
  it('enter returns positive x for forward direction', () => {
    expect(slideVariants.enter(1)).toEqual({ x: 300, opacity: 0 });
  });

  it('enter returns negative x for backward direction', () => {
    expect(slideVariants.enter(-1)).toEqual({ x: -300, opacity: 0 });
  });

  it('center is a static object with x:0 and opacity:1', () => {
    expect(slideVariants.center).toEqual({ x: 0, opacity: 1 });
  });

  it('exit returns positive x for backward direction', () => {
    expect(slideVariants.exit(-1)).toEqual({ x: 300, opacity: 0 });
  });

  it('exit returns negative x for forward direction', () => {
    expect(slideVariants.exit(1)).toEqual({ x: -300, opacity: 0 });
  });
});
