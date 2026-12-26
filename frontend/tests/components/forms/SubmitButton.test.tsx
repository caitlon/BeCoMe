import { createRef } from 'react';
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { SubmitButton } from '@/components/forms/SubmitButton';

describe('SubmitButton', () => {
  it('renders children as button text', () => {
    render(<SubmitButton>Submit Form</SubmitButton>);

    expect(screen.getByRole('button', { name: 'Submit Form' })).toBeInTheDocument();
  });

  it('has type submit by default', () => {
    render(<SubmitButton>Submit</SubmitButton>);

    expect(screen.getByRole('button')).toHaveAttribute('type', 'submit');
  });

  it('shows spinner when isLoading', () => {
    render(<SubmitButton isLoading>Submit</SubmitButton>);

    expect(screen.getByRole('button').querySelector('svg')).toBeInTheDocument();
  });

  it('shows loadingText when provided and isLoading', () => {
    render(
      <SubmitButton isLoading loadingText="Saving...">
        Submit
      </SubmitButton>
    );

    expect(screen.getByText('Saving...')).toBeInTheDocument();
  });

  it('shows children when isLoading but no loadingText', () => {
    render(<SubmitButton isLoading>Submit</SubmitButton>);

    expect(screen.getByText('Submit')).toBeInTheDocument();
  });

  it('is aria-disabled but not disabled when isLoading', () => {
    render(<SubmitButton isLoading>Submit</SubmitButton>);

    const button = screen.getByRole('button');
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).not.toBeDisabled();
  });

  it('is not aria-disabled when idle', () => {
    render(<SubmitButton>Submit</SubmitButton>);

    expect(screen.getByRole('button')).not.toHaveAttribute('aria-disabled');
  });

  it('ignores a click and Enter while isLoading', async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <SubmitButton isLoading onClick={onClick}>
          Submit
        </SubmitButton>
      </form>
    );
    const button = screen.getByRole('button');

    await user.click(button);
    button.focus();
    await user.keyboard('{Enter}');

    expect(onClick).not.toHaveBeenCalled();
    expect(onSubmit).not.toHaveBeenCalled();
    expect(button).toHaveFocus();
  });

  it('does not submit the form on Enter in a field while isLoading', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <input aria-label="Email" />
        <SubmitButton isLoading>Submit</SubmitButton>
      </form>
    );

    await user.type(screen.getByLabelText('Email'), 'a@b.cz{Enter}');

    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('submits and calls onClick when idle', async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <SubmitButton onClick={onClick}>Submit</SubmitButton>
      </form>
    );

    await user.click(screen.getByRole('button'));

    expect(onClick).toHaveBeenCalledTimes(1);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  // Leaving a field can put its error on the page and move the button from under the pointer.
  const where = { pressed: { clientX: 10, clientY: 10 }, away: { clientX: 10, clientY: 300 } };

  /** A button that stands at one place when it is pressed, and `movedDown` px lower from then on. */
  function pressable(button: HTMLElement, movedDown = 14) {
    vi.spyOn(button, 'getBoundingClientRect')
      .mockReturnValue(new DOMRect(0, movedDown, 100, 40))
      .mockReturnValueOnce(new DOMRect(0, 0, 100, 40));
  }

  it.each([
    ['clicks a submit button that moved from under the pointer', {}, 1],
    ['leaves a press that was dragged away called off', { releasedAt: 'away' }, 0],
    ['leaves the click to the browser when the release is on the button', { releasedOn: 'button' }, 0],
    ['leaves a press of another mouse button alone', { mouseButton: 2 }, 0],
    ['leaves a button that does not submit alone', { type: 'button' }, 0],
    ['leaves a button that stayed put: the pointer left it, or something lies over it', { movedDown: 0 }, 0],
    ['calls off a press during which the person scrolled', { scrolled: true }, 0],
  ] as const)('%s', (_case, press, clicks) => {
    const {
      type = 'submit',
      mouseButton = 0,
      releasedOn = 'page',
      releasedAt = 'pressed',
      movedDown = 14,
      scrolled = false,
    }: {
      type?: 'submit' | 'button';
      mouseButton?: number;
      releasedOn?: 'page' | 'button';
      releasedAt?: keyof typeof where;
      movedDown?: number;
      scrolled?: boolean;
    } = press;
    const onClick = vi.fn();
    const onMouseDown = vi.fn();
    render(
      <>
        <p>Page</p>
        <SubmitButton type={type} onClick={onClick} onMouseDown={onMouseDown}>
          Go
        </SubmitButton>
      </>
    );
    const button = screen.getByRole('button');
    pressable(button, movedDown);

    fireEvent.mouseDown(button, { button: mouseButton });
    if (scrolled) fireEvent.wheel(screen.getByText('Page'));
    fireEvent.mouseUp(releasedOn === 'button' ? button : screen.getByText('Page'), {
      button: mouseButton,
      ...where[releasedAt],
    });

    expect(onClick).toHaveBeenCalledTimes(clicks);
    expect(onMouseDown).toHaveBeenCalledTimes(1);
  });

  it('forgets a press whose release never came', () => {
    const onClick = vi.fn();
    render(
      <>
        <p>Page</p>
        <SubmitButton onClick={onClick}>Go</SubmitButton>
      </>
    );
    const button = screen.getByRole('button');
    pressable(button);
    fireEvent.mouseDown(button);

    fireEvent.mouseDown(screen.getByText('Page'));
    fireEvent.mouseUp(screen.getByText('Page'), where.pressed);

    expect(onClick).not.toHaveBeenCalled();
  });

  // The bot check's frame lets the pointer through while its form is marked.
  it.each([
    ['the release', () => fireEvent.mouseUp(document.body)],
    ['the next press', () => fireEvent.mouseDown(document.body)],
    ['a scroll', () => fireEvent.wheel(document.body)],
    ['the button leaving the page', (view: ReturnType<typeof render>) => view.rerender(<form aria-label="Form" />)],
  ])('marks its form while it is held, until %s', (_case, end) => {
    const view = render(
      <form aria-label="Form">
        <SubmitButton>Go</SubmitButton>
      </form>
    );
    const form = screen.getByRole('form');

    fireEvent.mouseDown(screen.getByRole('button'));
    expect(form).toHaveAttribute('data-pressing');

    end(view);
    expect(form).not.toHaveAttribute('data-pressing');
  });

  it('takes no press with Ctrl held, which opens the context menu of a Mac', () => {
    const onClick = vi.fn();
    render(
      <>
        <p>Page</p>
        <form aria-label="Form">
          <SubmitButton onClick={onClick}>Go</SubmitButton>
        </form>
      </>
    );
    const button = screen.getByRole('button');
    pressable(button);

    fireEvent.mouseDown(button, { ctrlKey: true });
    expect(screen.getByRole('form')).not.toHaveAttribute('data-pressing');

    fireEvent.mouseUp(screen.getByText('Page'), where.pressed);
    expect(onClick).not.toHaveBeenCalled();
  });

  it('is disabled when disabled prop is true', () => {
    render(<SubmitButton disabled>Submit</SubmitButton>);

    expect(screen.getByRole('button')).toBeDisabled();
  });

  it('has aria-busy when isLoading', () => {
    render(<SubmitButton isLoading>Submit</SubmitButton>);

    expect(screen.getByRole('button')).toHaveAttribute('aria-busy', 'true');
  });

  it('hands its ref to the button', () => {
    const ref = createRef<HTMLButtonElement>();

    render(<SubmitButton ref={ref}>Submit</SubmitButton>);

    expect(ref.current).toBe(screen.getByRole('button'));
  });
});
