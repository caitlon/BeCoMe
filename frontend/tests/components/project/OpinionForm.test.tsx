import { describe, it, expect, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { OpinionForm, useOpinionForm, OpinionFormOutput } from '@/components/project';
import { useRefusal } from '@/components/forms/useRefusal';
import { createProjectWithRole, createOpinion } from '@tests/factories/project';
import type { Opinion } from '@/types/api';

/**
 * OpinionForm receives its react-hook-form instance from the page container
 * (the form renders twice there, as a desktop column and a mobile tab, and both
 * copies share one set of values). This harness recreates that wiring.
 */
function Harness({
  myOpinion,
  isSaving = false,
  onSubmit = vi.fn(),
  onDelete = vi.fn(),
}: {
  myOpinion?: Opinion;
  isSaving?: boolean;
  onSubmit?: (values: OpinionFormOutput) => Promise<void>;
  onDelete?: () => void;
}) {
  const project = createProjectWithRole({ scale_min: 0, scale_max: 100, scale_unit: '%' });
  const form = useOpinionForm(project, myOpinion);
  const refusal = useRefusal(() => null);

  return (
    <OpinionForm
      form={form}
      refusal={refusal}
      project={project}
      myOpinion={myOpinion}
      isSaving={isSaving}
      onSubmit={onSubmit}
      onDelete={onDelete}
    />
  );
}

const existingOpinion = () =>
  createOpinion({
    user_id: 'user-1',
    position: 'Manager',
    lower_bound: 20,
    peak: 50,
    upper_bound: 80,
  });

describe('OpinionForm - Save/Update Button', () => {
  it('shows save button when no opinion exists', () => {
    render(<Harness />);

    expect(screen.getByRole('button', { name: 'Save Opinion' })).toBeInTheDocument();
  });

  it('shows update button when user has existing opinion', () => {
    render(<Harness myOpinion={existingOpinion()} />);

    expect(screen.getByRole('button', { name: 'Update Opinion' })).toBeInTheDocument();
  });

  it('disables update button when opinion values unchanged', () => {
    render(<Harness myOpinion={existingOpinion()} />);

    const button = screen.getByRole('button', { name: 'Update Opinion' });
    expect(button).toHaveAttribute('aria-disabled', 'true');
    // Off, but not gone from the tab order: a save ends in this state with the focus here.
    expect(button).toBeEnabled();
  });

  it('enables update button after editing a value', async () => {
    const user = userEvent.setup();
    render(<Harness myOpinion={existingOpinion()} />);

    const peakInput = screen.getByLabelText(/peak/i);
    await user.clear(peakInput);
    await user.type(peakInput, '55');

    const button = screen.getByRole('button', { name: 'Update Opinion' });
    expect(button).toBeEnabled();
    expect(button).not.toHaveAttribute('aria-disabled');
  });

  it('turns the button off while the opinion is saved', async () => {
    const user = userEvent.setup();
    const opinion = existingOpinion();
    const { rerender } = render(<Harness myOpinion={opinion} />);
    await user.type(screen.getByLabelText(/position/i), ' of a unit');

    rerender(<Harness myOpinion={opinion} isSaving />);

    const button = screen.getByRole('button', { name: 'Update Opinion' });
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toBeEnabled();
  });

  it('can be pressed while the fields are empty, and then says what is missing at each', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    const button = screen.getByRole('button', { name: 'Save Opinion' });
    expect(button).toBeEnabled();
    expect(button).not.toHaveAttribute('aria-disabled');

    await user.click(button);

    await waitFor(() =>
      expect(screen.getByLabelText('Position')).toHaveAccessibleDescription('Enter your position to save')
    );
    for (const name of [/lower/i, /peak/i, /upper/i]) {
      expect(screen.getByLabelText(name)).toHaveAttribute('aria-invalid', 'true');
      expect(screen.getByLabelText(name)).toHaveAccessibleDescription('Fill in all estimate fields');
    }
    expect(screen.getByText("This form can't be sent yet. Check the 4 fields marked above.")).toBeInTheDocument();
    // The focus and the description it is read with say it; nothing else does.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('has the error of the first wrong field on it when the focus arrives', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const position = screen.getByLabelText('Position');
    let heard: string | undefined;
    position.addEventListener('focus', () => {
      const id = position.getAttribute('aria-describedby')?.split(' ')[0];
      heard = id ? document.getElementById(id)?.textContent ?? undefined : undefined;
    });

    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => expect(position).toHaveFocus());
    expect(heard).toBe('Enter your position to save');
  });
});

describe('OpinionForm - Submission', () => {
  it('passes parsed numeric values to onSubmit', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(screen.getByLabelText(/lower/i), '20');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledWith(
        { position: 'Director', lower: 20, peak: 50, upper: 80 },
        expect.anything()
      );
    });
  });

  it('does not call onSubmit when ordering is invalid', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(screen.getByLabelText(/lower/i), '60');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => {
      expect(screen.getByText('Values must satisfy: lower ≤ peak ≤ upper')).toBeInTheDocument();
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('shows a scale-range error for out-of-range values', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(screen.getByLabelText(/lower/i), '10');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '150');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => {
      expect(screen.getByText('Values must be within scale range: 0-100')).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/upper/i)).toHaveAccessibleDescription(
      'Values must be within scale range: 0-100'
    );
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('clears the stale lower<=peak<=upper error once a sibling field is corrected', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(screen.getByLabelText(/lower/i), '20');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '40');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    // The ordering error attaches to `peak` (path: ["peak"]), even though
    // `upper` is the field that needs correcting.
    await waitFor(() => {
      expect(screen.getByText('Values must satisfy: lower ≤ peak ≤ upper')).toBeInTheDocument();
    });
    expect(onSubmit).not.toHaveBeenCalled();

    const upperInput = screen.getByLabelText(/upper/i);
    await user.clear(upperInput);
    await user.type(upperInput, '80');

    await waitFor(() => {
      expect(
        screen.queryByText('Values must satisfy: lower ≤ peak ≤ upper')
      ).not.toBeInTheDocument();
    });
  });

  it('accepts a position of exactly 255 characters', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);
    const position = 'p'.repeat(255);

    await user.click(screen.getByLabelText('Position'));
    await user.paste(position);
    await user.type(screen.getByLabelText(/lower/i), '20');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledWith(
        { position, lower: 20, peak: 50, upper: 80 },
        expect.anything()
      );
    });
  });

  it('rejects a position of 256 characters with a message and does not submit', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.click(screen.getByLabelText('Position'));
    await user.paste('p'.repeat(256));
    await user.type(screen.getByLabelText(/lower/i), '20');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => {
      expect(screen.getByText('Position must be at most 255 characters')).toBeInTheDocument();
    });
    expect(screen.getByLabelText('Position')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByRole('alert')).toHaveTextContent('Position must be at most 255 characters');
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('marks the invalid field with aria-invalid', async () => {
    const user = userEvent.setup();
    render(<Harness onSubmit={vi.fn().mockResolvedValue(undefined)} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(screen.getByLabelText(/lower/i), '60');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => {
      expect(screen.getByLabelText(/peak/i)).toHaveAttribute('aria-invalid', 'true');
    });
  });

  it('does not flash a validation error on the field being typed into before blur', async () => {
    const user = userEvent.setup();
    render(<Harness onSubmit={vi.fn().mockResolvedValue(undefined)} />);

    const lowerInput = screen.getByLabelText(/lower/i);
    // Type an out-of-range value into a pristine field WITHOUT blurring it.
    // mode:"onTouched" keeps the error hidden until blur, so the group
    // revalidation must not eagerly validate the field being edited.
    await user.type(lowerInput, '-5');
    expect(lowerInput).toHaveAttribute('aria-invalid', 'false');
    expect(
      screen.queryByText('Values must be within scale range: 0-100')
    ).not.toBeInTheDocument();

    // Blur -> onTouched now surfaces the error, so validation still works.
    await user.tab();
    await waitFor(() => {
      expect(lowerInput).toHaveAttribute('aria-invalid', 'true');
    });
  });

  it('surfaces the required error on the position field once it is blurred empty', async () => {
    const user = userEvent.setup();
    render(<Harness onSubmit={vi.fn().mockResolvedValue(undefined)} />);

    const positionInput = screen.getByLabelText('Position');
    await user.click(positionInput);
    await user.tab();

    await waitFor(() => {
      expect(positionInput).toHaveAttribute('aria-invalid', 'true');
    });
  });
});

describe('OpinionForm - Delete Opinion Link', () => {
  it('shows delete opinion link when user has opinion', () => {
    render(<Harness myOpinion={createOpinion({ user_id: 'user-1' })} />);

    expect(screen.getByText('Delete my opinion')).toBeInTheDocument();
  });

  it('does not show delete opinion link when user has no opinion', () => {
    render(<Harness />);

    expect(screen.queryByText('Delete my opinion')).not.toBeInTheDocument();
  });

  it('calls onDelete when the link is clicked', async () => {
    const user = userEvent.setup();
    const onDelete = vi.fn();
    render(<Harness myOpinion={createOpinion({ user_id: 'user-1' })} onDelete={onDelete} />);

    await user.click(screen.getByText('Delete my opinion'));

    expect(onDelete).toHaveBeenCalled();
  });
});

describe('OpinionForm - Form Inputs', () => {
  it('updates position input value on change', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const positionInput = screen.getByLabelText('Position');
    await user.type(positionInput, 'Director');

    expect(positionInput).toHaveValue('Director');
  });

  it('updates lower bound input value on change', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const lowerInput = screen.getByLabelText(/lower/i);
    await user.type(lowerInput, '25');

    expect(lowerInput).toHaveValue(25);
  });

  it('updates peak input value on change', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const peakInput = screen.getByLabelText(/peak/i);
    await user.type(peakInput, '50');

    expect(peakInput).toHaveValue(50);
  });

  it('updates upper bound input value on change', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const upperInput = screen.getByLabelText(/upper/i);
    await user.type(upperInput, '75');

    expect(upperInput).toHaveValue(75);
  });

  it('pre-fills fields from the existing opinion', () => {
    render(<Harness myOpinion={existingOpinion()} />);

    expect(screen.getByLabelText('Position')).toHaveValue('Manager');
    expect(screen.getByLabelText(/lower/i)).toHaveValue(20);
    expect(screen.getByLabelText(/peak/i)).toHaveValue(50);
    expect(screen.getByLabelText(/upper/i)).toHaveValue(80);
  });
});

describe('OpinionForm - Hint Messages', () => {
  it('has no hint about missing fields before a press', () => {
    render(<Harness />);

    expect(screen.getByRole('button', { name: 'Save Opinion' })).not.toHaveAttribute('aria-describedby');
    expect(screen.queryByText('Enter your position to save')).not.toBeInTheDocument();
    expect(screen.queryByText('Fill in all estimate fields')).not.toBeInTheDocument();
  });

  it('shows no changes hint when existing opinion values unchanged', () => {
    render(<Harness myOpinion={existingOpinion()} />);

    expect(screen.getByText('No changes to save')).toBeInTheDocument();
  });
});
