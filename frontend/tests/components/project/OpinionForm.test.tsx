import { describe, it, expect, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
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
  formKey,
  myOpinion,
  isSaving = false,
  onSubmit = vi.fn(),
  onDelete = vi.fn(),
}: {
  /** A new one mounts the form anew, as the layout and the tabs of the page do. */
  formKey?: string;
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
      key={formKey}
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
      expect(screen.getByLabelText(name)).toHaveAccessibleDescription('Enter a number Range: 0-100 %');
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
      expect(screen.getByText('Lower must not be above the peak')).toBeInTheDocument();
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
      'Values must be within scale range: 0-100 Range: 0-100 %'
    );
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('clears the error of the order once the peak is corrected', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(screen.getByLabelText(/lower/i), '60');
    await user.type(screen.getByLabelText(/peak/i), '50');
    await user.type(screen.getByLabelText(/upper/i), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));
    await screen.findByText('Lower must not be above the peak');

    const peak = screen.getByLabelText(/peak/i);
    await user.clear(peak);
    await user.type(peak, '70');

    await waitFor(() =>
      expect(screen.queryByText(/must not be above the peak/)).not.toBeInTheDocument()
    );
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
      expect(screen.getByLabelText(/lower/i)).toHaveAttribute('aria-invalid', 'true');
    });
    expect(screen.getByLabelText(/peak/i)).toHaveAttribute('aria-invalid', 'false');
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
    expect(screen.queryByText('Enter a number')).not.toBeInTheDocument();
  });

  it('shows no changes hint when existing opinion values unchanged', () => {
    render(<Harness myOpinion={existingOpinion()} />);

    expect(screen.getByText('No changes to save')).toBeInTheDocument();
  });
});

const NOT_A_NUMBER = 'This is not a number. Enter one such as 12.5.';
const ABOVE = 'Lower must not be above the peak';
const BELOW = 'Upper must not be below the peak';
const OFF_SCALE = 'Values must be within scale range: 0-100';

const field = (name: 'lower' | 'peak' | 'upper') => screen.getByLabelText(new RegExp(name, 'i'));

/**
 * What a browser does when a person types "-" or "1e" into an empty number field: the value stays
 * empty, so only the native input event fires, and the field alone knows that the text is no number.
 * The test DOM has no such state, so it is put on the element.
 */
const typeNoNumber = (input: HTMLElement) => {
  Object.defineProperty(input, 'validity', { configurable: true, get: () => ({ badInput: true }) });
  fireEvent.input(input);
};

describe('OpinionForm - What is not a number', () => {
  it('names it once the field is left, and an empty field asks for a number', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(field('lower'));
    typeNoNumber(field('lower'));
    expect(field('lower')).toHaveAttribute('aria-invalid', 'false');
    await user.tab();

    await waitFor(() =>
      expect(field('lower')).toHaveAccessibleDescription(`${NOT_A_NUMBER} Range: 0-100 %`)
    );

    await user.tab();
    await waitFor(() =>
      expect(field('peak')).toHaveAccessibleDescription('Enter a number Range: 0-100 %')
    );
  });

  it('says it while typing into a field that was left before', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(field('lower'));
    await user.tab();
    await screen.findByText('Enter a number');

    await user.click(field('lower'));
    typeNoNumber(field('lower'));

    expect(await screen.findByText(NOT_A_NUMBER)).toBeInTheDocument();
  });

  it('names it at a submit, also in a field that was never left', async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness onSubmit={onSubmit} />);
    typeNoNumber(field('peak'));

    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() =>
      expect(field('peak')).toHaveAccessibleDescription(`${NOT_A_NUMBER} Range: 0-100 %`)
    );
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('does not keep naming it once the form is mounted anew with an empty field', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<Harness formKey="columns" />);
    await user.click(field('lower'));
    typeNoNumber(field('lower'));
    await user.tab();
    await screen.findByText(NOT_A_NUMBER);

    rerender(<Harness formKey="tabs" />);

    await waitFor(() =>
      expect(field('lower')).toHaveAccessibleDescription('Enter a number Range: 0-100 %')
    );
  });

  it('empties the field of it when the form is emptied', async () => {
    const opinion = existingOpinion();
    const { rerender } = render(<Harness myOpinion={opinion} />);
    // React writes to a field only when its value changes, and here it was empty already.
    await userEvent.setup().clear(field('lower'));
    const written = vi.spyOn(field('lower') as HTMLInputElement, 'value', 'set');

    rerender(<Harness />);

    expect(written).toHaveBeenCalledWith('');
  });
});

describe('OpinionForm - The order of the three values', () => {
  it.each([
    ['lower is above the peak', { lower: '60', peak: '50' }, 'lower', ABOVE],
    ['upper is below the peak', { peak: '50', upper: '40' }, 'upper', BELOW],
    ['lower is above the peak and the scale', { lower: '150', peak: '50' }, 'lower', ABOVE],
    ['upper is below the peak and the scale', { peak: '50', upper: '-5' }, 'upper', BELOW],
  ] as const)('says at once that the %s, whatever the rest holds', async (_, typed, at, message) => {
    const user = userEvent.setup();
    render(<Harness />);

    for (const [name, value] of Object.entries(typed)) {
      await user.type(field(name as 'lower' | 'peak' | 'upper'), value);
    }
    await user.tab();

    await waitFor(() =>
      expect(field(at)).toHaveAccessibleDescription(`${message} Range: 0-100 %`)
    );
    expect(field('peak')).toHaveAttribute('aria-invalid', 'false');
  });

  it.each([
    ['10', 'lower', ABOVE],
    ['90', 'upper', BELOW],
  ] as const)(
    'says at a saved bound that was never touched that a peak of %s breaks it',
    async (typed, at, message) => {
      const user = userEvent.setup();
      render(<Harness myOpinion={existingOpinion()} />);

      await user.clear(field('peak'));
      await user.type(field('peak'), typed);
      // Quiet while the number it is compared with is still being typed.
      expect(screen.queryByText(message)).not.toBeInTheDocument();
      await user.tab();

      await waitFor(() =>
        expect(field(at)).toHaveAccessibleDescription(`${message} Range: 0-100 %`)
      );
      expect(field('peak')).toHaveAttribute('aria-invalid', 'false');

      // Once it is said, it follows the typing.
      await user.clear(field('peak'));
      await user.type(field('peak'), '50');
      await waitFor(() => expect(screen.queryByText(message)).not.toBeInTheDocument());
    }
  );

  it('says nothing of the order while the peak is still being typed', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.type(field('lower'), '20');
    await user.tab();
    await user.keyboard('5');

    expect(field('lower')).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.tab();
    await waitFor(() =>
      expect(field('lower')).toHaveAccessibleDescription(`${ABOVE} Range: 0-100 %`)
    );
  });

  it('keeps a standing error as it is while the peak is typed, until it goes', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.type(field('lower'), '60');
    await user.type(field('upper'), '100');
    await user.type(field('peak'), '1');
    await user.tab();
    const alert = await screen.findByRole('alert');

    await user.type(field('peak'), '0');

    // The same element: a new one would be read out again.
    expect(screen.getByRole('alert')).toBe(alert);
    await user.type(field('peak'), '0');
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('does not ask for an empty field that was never touched', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.type(field('lower'), '150');
    await user.tab();

    await waitFor(() =>
      expect(field('lower')).toHaveAccessibleDescription(`${OFF_SCALE} Range: 0-100 %`)
    );
    expect(screen.queryByText('Enter a number')).not.toBeInTheDocument();
    expect(field('peak')).toHaveAttribute('aria-invalid', 'false');
    expect(field('upper')).toHaveAttribute('aria-invalid', 'false');
  });

  it('says that an upper value below the scale is off it while the peak is empty', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.type(field('upper'), '-5');
    await user.tab();

    await waitFor(() =>
      expect(field('upper')).toHaveAccessibleDescription(`${OFF_SCALE} Range: 0-100 %`)
    );
  });

  it.each(['150', '-5'])(
    'says at a peak of %s that it is off the scale, and nothing of the order',
    async (peak) => {
      const user = userEvent.setup();
      render(<Harness />);

      await user.type(field('lower'), '20');
      await user.type(field('peak'), peak);
      await user.type(field('upper'), '80');
      await user.tab();

      await waitFor(() =>
        expect(field('peak')).toHaveAccessibleDescription(
          'Values must be within scale range: 0-100 Range: 0-100 %'
        )
      );
      expect(field('lower')).toHaveAttribute('aria-invalid', 'false');
      expect(field('upper')).toHaveAttribute('aria-invalid', 'false');
    }
  );

  it('ties the range of the scale to each value, and shows no number in an empty field', () => {
    render(<Harness />);

    for (const name of ['lower', 'peak', 'upper'] as const) {
      expect(field(name)).toHaveAccessibleDescription('Range: 0-100 %');
      expect(field(name)).not.toHaveAttribute('placeholder');
    }
  });
});
