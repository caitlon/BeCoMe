import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import i18n from '@/i18n';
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
  scaleMin = 0,
  isLoading = false,
}: {
  /** A new one mounts the form anew, as the layout and the tabs of the page do. */
  formKey?: string;
  myOpinion?: Opinion;
  isSaving?: boolean;
  onSubmit?: (values: OpinionFormOutput) => Promise<void>;
  onDelete?: () => void;
  scaleMin?: number;
  /** The page holds the state of the form before the project has come. */
  isLoading?: boolean;
}) {
  const project = isLoading
    ? null
    : createProjectWithRole({ scale_min: scaleMin, scale_max: 100, scale_unit: '%' });
  const form = useOpinionForm(project, myOpinion);
  const refusal = useRefusal(() => null);
  if (!project) return null;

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

  it.each([
    ['lower', '25'],
    ['peak', '55'],
    ['upper', '85'],
  ] as const)('enables update button after another %s alone', async (name, typed) => {
    const user = userEvent.setup();
    render(<Harness myOpinion={existingOpinion()} />);

    await user.clear(field(name));
    await user.type(field(name), typed);

    expect(screen.getByRole('button', { name: 'Update Opinion' })).not.toHaveAttribute('aria-disabled');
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

    expect(lowerInput).toHaveValue('25');
  });

  it('updates peak input value on change', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const peakInput = screen.getByLabelText(/peak/i);
    await user.type(peakInput, '50');

    expect(peakInput).toHaveValue('50');
  });

  it('updates upper bound input value on change', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const upperInput = screen.getByLabelText(/upper/i);
    await user.type(upperInput, '75');

    expect(upperInput).toHaveValue('75');
  });

  it('pre-fills fields from the existing opinion', () => {
    render(<Harness myOpinion={existingOpinion()} />);

    expect(screen.getByLabelText('Position')).toHaveValue('Manager');
    expect(screen.getByLabelText(/lower/i)).toHaveValue('20');
    expect(screen.getByLabelText(/peak/i)).toHaveValue('50');
    expect(screen.getByLabelText(/upper/i)).toHaveValue('80');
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

describe('OpinionForm - What is not a number', () => {
  it('names it once the field is left, and an empty field asks for a number', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.type(field('lower'), '-');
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

    await user.type(field('lower'), '-');

    expect(await screen.findByText(NOT_A_NUMBER)).toBeInTheDocument();
  });

  it('names it at a submit, also in a field that was never left', async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness onSubmit={onSubmit} />);

    await user.type(field('peak'), '-{Enter}');

    await waitFor(() =>
      expect(field('peak')).toHaveAccessibleDescription(`${NOT_A_NUMBER} Range: 0-100 %`)
    );
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('keeps the text and its message when the form is mounted anew', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<Harness formKey="columns" />);
    await user.type(field('lower'), '-');
    await user.tab();
    await screen.findByText(NOT_A_NUMBER);

    rerender(<Harness formKey="tabs" />);

    expect(field('lower')).toHaveValue('-');
    expect(field('lower')).toHaveAccessibleDescription(`${NOT_A_NUMBER} Range: 0-100 %`);
  });

  it('empties the field of it when the form is emptied', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<Harness myOpinion={existingOpinion()} />);
    await user.clear(field('lower'));
    await user.type(field('lower'), '-');

    rerender(<Harness />);

    await waitFor(() => expect(field('lower')).toHaveValue(''));
  });
});

const COMMA_UNCLEAR = 'A comma can stand for thousands or for decimals. Write 1234 or 1.234.';
const preview = () => screen.queryByLabelText(/preview of your fuzzy/i);

describe('OpinionForm - A decimal comma', () => {
  it('is read as a point is, by the preview and by the save', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(field('lower'), '2,5');
    await user.type(field('peak'), '3.5');
    await user.type(field('upper'), '4,25');

    expect(preview()).toHaveTextContent('2.5');
    expect(preview()).toHaveTextContent('4.25');
    expect(field('lower')).toHaveValue('2,5');

    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith(
        { position: 'Director', lower: 2.5, peak: 3.5, upper: 4.25 },
        expect.anything()
      )
    );
  });

  it('draws no preview while a field holds no number', async () => {
    const user = userEvent.setup();
    render(<Harness myOpinion={existingOpinion()} />);
    expect(preview()).toBeInTheDocument();

    await user.clear(field('lower'));
    await user.type(field('lower'), '-');

    expect(preview()).not.toBeInTheDocument();
  });

  it('is no change when it writes the saved number another way', async () => {
    const user = userEvent.setup();
    render(
      <Harness
        myOpinion={createOpinion({
          user_id: 'user-1',
          position: 'Manager',
          lower_bound: 20,
          peak: 30,
          upper_bound: 80,
        })}
      />
    );

    await user.clear(field('peak'));
    await user.type(field('peak'), '30,0');

    expect(screen.getByRole('button', { name: 'Update Opinion' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(screen.getByText('No changes to save')).toBeInTheDocument();
  });

  it('counts a text that is no number as a change', async () => {
    const user = userEvent.setup();
    render(<Harness myOpinion={existingOpinion()} />);

    await user.clear(field('peak'));
    await user.type(field('peak'), 'abc');

    expect(screen.getByRole('button', { name: 'Update Opinion' })).not.toHaveAttribute('aria-disabled');
  });

  it('is asked about where it could stand for thousands', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(field('lower'), '1,234');
    await user.type(field('peak'), '50');
    await user.type(field('upper'), '80');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() =>
      expect(field('lower')).toHaveAccessibleDescription(`${COMMA_UNCLEAR} Range: 0-100 %`)
    );
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('gets the full keyboard, which has a point, before the focus comes back', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const lower = field('lower');
    const keypads: (string | null)[] = [];
    lower.addEventListener('focus', () => keypads.push(lower.getAttribute('inputmode')));
    await user.type(screen.getByLabelText('Position'), 'Director');
    await user.type(lower, '1,234');
    expect(lower).toHaveAttribute('inputmode', 'decimal');

    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => expect(lower).toHaveFocus());
    expect(keypads).toEqual(['decimal', null]);
  });

  it('keeps the full keyboard while the number is put right, until the field is left', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const lower = field('lower');
    await user.type(lower, '1,234');
    await user.tab();
    await screen.findByText(COMMA_UNCLEAR);

    await user.type(lower, '{Backspace}');

    await waitFor(() => expect(lower).toHaveAttribute('aria-invalid', 'false'));
    expect(lower).not.toHaveAttribute('inputmode');
    await user.tab();
    expect(lower).toHaveAttribute('inputmode', 'decimal');
  });

  it('keeps the decimal keypad when the question comes while the number is typed', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const lower = field('lower');
    await user.type(lower, '5');
    await user.tab();
    await user.clear(lower);

    await user.type(lower, '1,234');

    await screen.findByText(COMMA_UNCLEAR);
    expect(lower).toHaveFocus();
    expect(lower).toHaveAttribute('inputmode', 'decimal');
    await user.tab();
    expect(lower).not.toHaveAttribute('inputmode');
  });

  it('goes back to the decimal keypad when the opinion is deleted', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<Harness myOpinion={existingOpinion()} />);
    await user.clear(field('lower'));
    await user.type(field('lower'), '1,234');
    await user.tab();
    await screen.findByText(COMMA_UNCLEAR);

    rerender(<Harness />);

    await waitFor(() => expect(field('lower')).toHaveAttribute('inputmode', 'decimal'));
  });

  it.each(['-', '150', '{Backspace}'])('keeps the decimal keypad for any other fault: "%s"', async (typed) => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.type(field('lower'), typed);
    await user.tab();

    await waitFor(() => expect(field('lower')).toHaveAttribute('aria-invalid', 'true'));
    expect(field('lower')).toHaveAttribute('inputmode', 'decimal');
  });

  it('before three digits is a decimal comma on a Czech page', async () => {
    await i18n.changeLanguage('cs');
    try {
      const user = userEvent.setup();
      const onSubmit = vi.fn().mockResolvedValue(undefined);
      render(<Harness onSubmit={onSubmit} />);

      await user.type(screen.getByLabelText('Pozice'), 'Director');
      await user.type(screen.getByLabelText(/dolní/i), '1,234');
      await user.type(screen.getByLabelText(/vrchol/i), '50');
      await user.type(screen.getByLabelText(/horní/i), '80{Enter}');

      await waitFor(() =>
        expect(onSubmit).toHaveBeenCalledWith(
          { position: 'Director', lower: 1.234, peak: 50, upper: 80 },
          expect.anything()
        )
      );
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it.each([
    [0, 'decimal'],
    [-10, null],
  ])('asks a scale from %s for the keypad "%s"', (scaleMin, keypad) => {
    render(<Harness scaleMin={scaleMin} />);

    for (const name of ['lower', 'peak', 'upper'] as const) {
      expect(field(name).getAttribute('inputmode')).toBe(keypad);
    }
  });
});

const switchTo = (language: 'en' | 'cs') => act(async () => void (await i18n.changeLanguage(language)));

describe('OpinionForm - A switch of the language', () => {
  afterEach(async () => {
    await switchTo('en');
  });

  it('takes the question about a comma back on a Czech page, and reads the number', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const lower = field('lower');
    await user.type(field('peak'), '50');
    await user.type(field('upper'), '80');
    await user.type(lower, '1,234');
    await user.tab();
    await screen.findByText(COMMA_UNCLEAR);

    await switchTo('cs');

    await waitFor(() => expect(lower).toHaveAttribute('aria-invalid', 'false'));
    expect(screen.getByLabelText(/náhled fuzzy/i)).toHaveTextContent('1.234');
  });

  it('asks about a comma that a Czech page read as a decimal one', async () => {
    await switchTo('cs');
    const user = userEvent.setup();
    render(<Harness />);
    const lower = screen.getByLabelText(/dolní/i);
    await user.type(lower, '1,234');
    await user.tab();
    expect(lower).toHaveAttribute('aria-invalid', 'false');

    await switchTo('en');

    await waitFor(() =>
      expect(lower).toHaveAccessibleDescription(`${COMMA_UNCLEAR} Range: 0-100 %`)
    );
  });

  it('says a standing message of an empty field in the new language', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const lower = field('lower');
    await user.click(lower);
    await user.tab();
    await screen.findByText('Enter a number');

    await switchTo('cs');

    await waitFor(() => expect(lower).toHaveAccessibleDescription(/^Zadejte číslo /));
  });

  it('says a standing message of the position in the new language', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const position = screen.getByLabelText('Position');
    await user.click(position);
    await user.tab();
    await screen.findByText('Enter your position to save');

    await switchTo('cs');

    await waitFor(() => expect(position).toHaveAccessibleDescription('Vyplňte pozici pro uložení'));
  });

  it('judges nothing before the project and its scale have come', async () => {
    const opinion = existingOpinion();
    const { rerender } = render(<Harness myOpinion={opinion} isLoading />);

    await switchTo('cs');
    rerender(<Harness myOpinion={opinion} />);
    await act(() => new Promise<void>((resolve) => setTimeout(resolve)));

    for (const name of [/dolní/i, /vrchol/i, /horní/i]) {
      expect(screen.getByLabelText(name)).toHaveAttribute('aria-invalid', 'false');
    }
  });

  it('judges nothing when the form appears', async () => {
    // Saved before the scale shrank: a judgement would find it off the scale.
    render(<Harness myOpinion={createOpinion({ lower_bound: 20, peak: 50, upper_bound: 150 })} />);

    await act(() => new Promise<void>((resolve) => setTimeout(resolve)));

    expect(field('upper')).toHaveAttribute('aria-invalid', 'false');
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
