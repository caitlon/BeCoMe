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
  it.each([
    ['clicks a submit button that moved from under the pointer', 'submit', 0, 'page', 'pressed', 1],
    ['leaves a press that was dragged away called off', 'submit', 0, 'page', 'away', 0],
    ['leaves the click to the browser when the release is on the button', 'submit', 0, 'button', 'pressed', 0],
    ['leaves a press of another mouse button alone', 'submit', 2, 'page', 'pressed', 0],
    ['leaves a button that does not submit alone', 'button', 0, 'page', 'pressed', 0],
  ] as const)('%s', (_case, type, mouseButton, releasedOn, releasedAt, clicks) => {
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
    vi.spyOn(button, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 100, 40));

    fireEvent.mouseDown(button, { button: mouseButton });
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
    vi.spyOn(button, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 100, 40));
    fireEvent.mouseDown(button);

    fireEvent.mouseDown(screen.getByText('Page'));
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
