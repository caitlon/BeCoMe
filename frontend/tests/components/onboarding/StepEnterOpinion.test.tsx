import { afterEach, describe, it, expect, vi } from 'vitest';
import { act, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import i18n from '@/i18n';
import { StepEnterOpinion } from '@/components/onboarding/StepEnterOpinion';

// The shared mock drops `animate`, which is where the preview gets its points from.
vi.mock('framer-motion', () => ({
  ...framerMotionMock,
  m: {
    ...framerMotionMock.m,
    polygon: ({ initial, animate }: { initial: unknown; animate: { points: string } }) => (
      <polygon points={animate.points} data-initial={JSON.stringify(initial)} />
    ),
  },
}));
const loaded = vi.hoisted(() => ({ current: true }));
vi.mock('@/components/Motion', () => ({ useMotionLoaded: () => loaded.current }));

const RULE = 'Values must satisfy: 0 ≤ Lowest ≤ Best guess ≤ Highest ≤ 100';
const NOT_A_NUMBER = 'This is not a number. Enter one such as 12.5.';
const THOUSANDS = 'A comma can stand for thousands or for decimals. Write 1234 or 1.234.';

type Name = 'Lowest' | 'Highest' | 'Best guess';
const field = (name: Name) => screen.getByRole('textbox', { name });
// In the order they are asked in.
const fields = () => [field('Lowest'), field('Highest'), field('Best guess')];
const marked = () => fields().map((input) => input.getAttribute('aria-invalid'));
const alerts = () => screen.queryAllByRole('alert').map((alert) => alert.textContent);

/** Types into a field without leaving it. */
async function retype(user: ReturnType<typeof userEvent.setup>, name: Name, text: string) {
  await user.clear(field(name));
  await user.type(field(name), text);
}

afterEach(async () => {
  loaded.current = true;
  await act(() => i18n.changeLanguage('en'));
});

describe('StepEnterOpinion', () => {
  it('does not draw the preview anew when the animations come', () => {
    loaded.current = false;
    const { container, rerender } = render(<StepEnterOpinion />);
    const preview = container.querySelector('polygon');

    loaded.current = true;
    rerender(<StepEnterOpinion />);

    expect(container.querySelector('polygon')).toBe(preview);
  });

  it.each([
    [true, '{"opacity":0}'],
    [false, 'false'],
  ])('fades the preview in only when it can move: %s', (canMove, initial) => {
    loaded.current = canMove;
    const { container } = render(<StepEnterOpinion />);

    expect(container.querySelector('polygon')).toHaveAttribute('data-initial', initial);
  });

  it('renders 3 fields', () => {
    render(<StepEnterOpinion />);

    expect(screen.getByLabelText(/lowest|nejnižší/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/best guess|nejlepší odhad/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/highest|nejvyšší/i)).toBeInTheDocument();
  });

  it('displays default values (30, 50, 70)', () => {
    render(<StepEnterOpinion />);

    expect(screen.getByLabelText(/lowest|nejnižší/i)).toHaveValue('30');
    expect(screen.getByLabelText(/best guess|nejlepší odhad/i)).toHaveValue('50');
    expect(screen.getByLabelText(/highest|nejvyšší/i)).toHaveValue('70');
  });

  it('renders triangle preview SVG with aria-labelledby', () => {
    render(<StepEnterOpinion />);

    const svg = screen.getByLabelText(/triangle preview/i);
    expect(svg).toBeInTheDocument();
  });

  it('shows valid triangle when lower <= peak <= upper', () => {
    const { container } = render(<StepEnterOpinion />);

    // 30, 50 and 70 on an axis of 244 pixels that starts at 28, in the drawing of 300 by 130 that
    // stands before the card is measured, with the base at 92 and the peak at 24
    expect(container.querySelector('polygon')).toHaveAttribute('points', '101.2,92 150,24 198.79999999999998,92');
  });

  it('shows error text when triangle is invalid (lower > peak)', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const lowerInput = screen.getByLabelText(/lowest|nejnižší/i);

    // Clear and type 80 (> peak=50)
    await user.clear(lowerInput);
    await user.type(lowerInput, '80');

    // The sentence stands where the triangle was
    expect(screen.getByText('Your triangle will appear here')).toHaveClass('text-destructive');
    expect(screen.getByLabelText(/triangle preview/i).querySelector('polygon')).toBeNull();
  });

  it('updates triangle when inputs change', async () => {
    const user = userEvent.setup();
    const { container } = render(<StepEnterOpinion />);

    const peakInput = screen.getByLabelText(/best guess|nejlepší odhad/i);
    await user.clear(peakInput);
    await user.type(peakInput, '60');

    // Triangle still valid (30 <= 60 <= 70), so the polygon should exist
    const polygon = container.querySelector('polygon');
    expect(polygon).toBeInTheDocument();
  });

  it('keeps a typed 0 in lower, peak and upper instead of falling back', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    for (const label of [/lowest|nejnižší/i, /best guess|nejlepší odhad/i, /highest|nejvyšší/i]) {
      const input = screen.getByLabelText(label);
      await user.clear(input);
      await user.type(input, '0');
    }

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['0', '0', '0']);
  });

  it.each([
    ['Lowest', '30'],
    ['Highest', '70'],
    ['Best guess', '50'],
  ] as const)('draws no triangle while "%s" is empty, and draws it again', async (name, typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);
    const svg = screen.getByLabelText(/triangle preview/i);

    await user.clear(field(name));

    const sentence = screen.getByText('Your triangle will appear here');
    expect(sentence).toHaveClass('text-muted-foreground');
    expect(sentence).not.toHaveClass('text-destructive');
    expect(svg.querySelector('polygon')).toBeNull();
    expect(svg.querySelectorAll('text[font-weight="bold"]')).toHaveLength(0);
    expect(svg.outerHTML).not.toContain('NaN');

    await user.tab();
    expect(marked()).toEqual(['false', 'false', 'false']);
    expect(alerts()).toEqual([]);

    await user.type(field(name), typed);

    expect(screen.queryByText('Your triangle will appear here')).not.toBeInTheDocument();
    expect(svg.querySelector('polygon')).toHaveAttribute('points', '101.2,92 150,24 198.79999999999998,92');
  });

  it('reads a decimal comma and leaves the field as typed', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);
    const lower = screen.getByLabelText(/lowest|nejnižší/i);

    await user.clear(lower);
    await user.type(lower, '30,5');

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['30.5', '50', '70']);
    expect(lower).toHaveValue('30,5');
  });

  // Each of them begins with digits or a sign that would still draw, read in part or as empty.
  it.each(['-', 'abc', '1,234', '30x'])('draws no triangle for "%s"', async (typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);
    const lower = screen.getByLabelText(/lowest|nejnižší/i);

    await user.clear(lower);
    await user.type(lower, typed);

    const svg = screen.getByLabelText(/triangle preview/i);
    expect(screen.getByText('Your triangle will appear here')).toBeInTheDocument();
    expect(svg.querySelector('polygon')).toBeNull();
    expect(svg.outerHTML).not.toContain('NaN');
  });

  it('asks for the decimal keypad, as no value here is below zero', () => {
    render(<StepEnterOpinion />);

    for (const label of [/lowest|nejnižší/i, /best guess|nejlepší odhad/i, /highest|nejvyšší/i]) {
      expect(screen.getByLabelText(label)).toHaveAttribute('inputmode', 'decimal');
    }
  });

  it('draws two decimals at most of a long number and leaves the field as typed', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    for (const [label, typed] of [
      [/lowest|nejnižší/i, '33.333333'],
      [/best guess|nejlepší odhad/i, '50.005001'],
      [/highest|nejvyšší/i, '66.666667'],
    ] as const) {
      const input = screen.getByLabelText(label);
      await user.clear(input);
      await user.type(input, typed);
    }

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['33.33', '50.01', '66.67']);
    expect(screen.getByLabelText(/lowest|nejnižší/i)).toHaveValue('33.333333');
  });

  it.each([
    [/lowest|nejnižší/i, '-1000'],
    [/highest|nejvyšší/i, '1234.75'],
  ])('shows the sentence for a value off the scale: %s %s', async (label, typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const input = screen.getByLabelText(label);
    await user.clear(input);
    await user.type(input, typed);

    expect(screen.getByText('Your triangle will appear here')).toBeInTheDocument();
    expect(screen.getByLabelText(/triangle preview/i).querySelector('polygon')).toBeNull();
    expect(screen.getByText(/0 ≤ Lowest ≤ Best guess ≤ Highest ≤ 100/)).toBeInTheDocument();
  });

  it.each([
    [/lowest|nejnižší/i, '0'],
    [/highest|nejvyšší/i, '100'],
  ])('draws the triangle for a value at the end of the scale: %s %s', async (label, typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const input = screen.getByLabelText(label);
    await user.clear(input);
    await user.type(input, typed);

    expect(screen.getByLabelText(/triangle preview/i).querySelector('polygon')).not.toBeNull();
  });

  it('updates upper input value on change', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const upperInput = screen.getByLabelText(/highest|nejvyšší/i);
    await user.clear(upperInput);
    await user.type(upperInput, '90');

    expect(upperInput).toHaveValue('90');
  });

  describe('the fields', () => {
    it('asks for the lowest, then the highest, then the best guess, with no hint under them', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      expect(screen.getAllByRole('textbox')).toEqual(fields());
      for (const next of fields()) {
        await user.tab();
        expect(next).toHaveFocus();
      }
      expect(screen.queryByText(/pessimis|optimis|preferred/i)).not.toBeInTheDocument();
    });

    it.each([
      ['en', 'Try it yourself:', 'Enter the lowest and the highest value that you still find plausible, and your best guess.'],
      [
        'cs',
        'Vyzkoušejte si to:',
        'Zadejte nejnižší a nejvyšší hodnotu, kterou ještě považujete za rozumnou, a svůj nejlepší odhad.',
      ],
    ])('describes the group of the three by what it asks for, in %s', async (language, group, sentence) => {
      await act(() => i18n.changeLanguage(language));
      render(<StepEnterOpinion />);

      expect(screen.getByRole('group', { name: group })).toHaveAccessibleDescription(sentence);
    });
  });

  describe('a wrong estimate', () => {
    it('marks nothing and ties each field to the rule before anything is touched', () => {
      render(<StepEnterOpinion />);

      expect(marked()).toEqual(['false', 'false', 'false']);
      for (const input of fields()) expect(input).toHaveAccessibleDescription(RULE);
      expect(alerts()).toEqual([]);
    });

    it('tells the fault once the field is left, with the rule drawn as the error', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await retype(user, 'Lowest', '80');
      expect(marked()).toEqual(['false', 'false', 'false']);
      expect(alerts()).toEqual([]);
      await user.tab();

      expect(marked()).toEqual(['true', 'false', 'false']);
      expect(alerts()).toEqual([RULE]);
      expect(screen.getAllByText(RULE)).toHaveLength(1);
      expect(field('Lowest')).toHaveClass('border-destructive', 'pr-8');
      expect(field('Lowest').parentElement?.querySelector('svg')).not.toBeNull();
      expect(field('Best guess').parentElement?.querySelector('svg')).toBeNull();
      for (const input of fields()) expect(input).toHaveAccessibleDescription(RULE);
    });

    it('says nothing of a number at any of its keys', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await user.clear(field('Highest'));
      for (const key of ['1', '0', '0']) {
        await user.type(field('Highest'), key);
        expect(marked()).toEqual(['false', 'false', 'false']);
        expect(alerts()).toEqual([]);
      }
    });

    it('drops the mark and the alert while the number is repaired', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      await retype(user, 'Lowest', '80');
      await user.tab();

      await retype(user, 'Lowest', '2');

      expect(marked()).toEqual(['false', 'false', 'false']);
      expect(alerts()).toEqual([]);
    });

    it('does not mark a repaired field again before it is left', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      await retype(user, 'Lowest', '80');
      await user.tab();

      await retype(user, 'Lowest', '20');
      await user.type(field('Lowest'), '0');

      expect(marked()).toEqual(['false', 'false', 'false']);
      expect(alerts()).toEqual([]);
    });

    it('keeps the standing alert while another digit is typed', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      await retype(user, 'Lowest', '80');
      await user.tab();
      const alert = screen.getByRole('alert');

      await user.type(field('Lowest'), '1');

      expect(screen.getByRole('alert')).toBe(alert);
    });

    it('lets every filled field speak once one is left', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await retype(user, 'Best guess', '20');
      await user.tab();

      expect(marked()).toEqual(['true', 'false', 'false']);
      expect(alerts()).toEqual([RULE]);
    });

    it('finds no fault in bounds in order beside an emptied best guess', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await user.clear(field('Best guess'));
      await retype(user, 'Lowest', '60');
      await retype(user, 'Highest', '80');
      await user.tab();

      expect(marked()).toEqual(['false', 'false', 'false']);
      expect(alerts()).toEqual([]);
      expect(screen.getByText('Your triangle will appear here')).toHaveClass('text-muted-foreground');
    });

    it('marks the highest alone, below the lowest, beside an emptied best guess', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await user.clear(field('Best guess'));
      await retype(user, 'Lowest', '60');
      await retype(user, 'Highest', '40');
      expect(alerts()).toEqual([]);
      await user.tab();

      expect(marked()).toEqual(['false', 'true', 'false']);
      expect(alerts()).toEqual([RULE]);
      expect(screen.getByText('Your triangle will appear here')).toHaveClass('text-destructive');
    });

    it('marks the highest, below the lowest, beside a best guess off the scale', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await retype(user, 'Best guess', '150');
      await retype(user, 'Lowest', '30');
      await retype(user, 'Highest', '20');
      await user.tab();

      expect(marked()).toEqual(['false', 'true', 'true']);
      expect(alerts()).toEqual([RULE]);
    });

    it('takes an emptied field for no fault', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await user.clear(field('Best guess'));
      await user.tab();

      expect(marked()).toEqual(['false', 'false', 'false']);
      expect(alerts()).toEqual([]);
    });

    it('names what is wrong with a text that is no number before the rule', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await retype(user, 'Lowest', 'abc');
      await user.tab();

      expect(marked()).toEqual(['true', 'false', 'false']);
      expect(alerts()).toEqual([NOT_A_NUMBER]);
      expect(field('Lowest')).toHaveAccessibleDescription(`${NOT_A_NUMBER} ${RULE}`);
      expect(field('Best guess')).toHaveAccessibleDescription(RULE);
    });

    it('says one message for each different fault of a number, and each field names its own', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await retype(user, 'Lowest', 'abc');
      await retype(user, 'Best guess', '1,234');
      await retype(user, 'Highest', 'x');
      await user.tab();

      expect(marked()).toEqual(['true', 'true', 'true']);
      expect(alerts()).toEqual([NOT_A_NUMBER, THOUSANDS]);
      expect(field('Highest')).toHaveAccessibleDescription(`${NOT_A_NUMBER} ${RULE}`);
      expect(field('Best guess')).toHaveAccessibleDescription(`${THOUSANDS} ${RULE}`);
    });

    it('tells a fault of number and one of order together', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);

      await retype(user, 'Lowest', 'abc');
      await retype(user, 'Highest', '10');
      await user.tab();

      expect(marked()).toEqual(['true', 'true', 'false']);
      expect(alerts()).toEqual([NOT_A_NUMBER, RULE]);
      expect(field('Highest')).toHaveAccessibleDescription(RULE);
    });

    it('opens the full keyboard for the field that is asked about its comma', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      const lower = field('Lowest');
      await retype(user, 'Lowest', '1,234');
      expect(lower).toHaveAttribute('inputmode', 'decimal');

      await user.tab();

      expect(lower).not.toHaveAttribute('inputmode');
      expect(field('Best guess')).toHaveAttribute('inputmode', 'decimal');
    });

    it('waits for the field to be left when one fault becomes another', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      const upper = field('Highest');
      await retype(user, 'Highest', '7o');
      await user.tab();
      expect(alerts()).toEqual([NOT_A_NUMBER]);

      await user.type(upper, '{Backspace}');

      expect(upper).toHaveValue('7');
      expect(alerts()).toEqual([]);
      expect(upper).toHaveAttribute('aria-invalid', 'false');
      await user.tab();
      expect(alerts()).toEqual([RULE]);
      expect(upper).toHaveAttribute('aria-invalid', 'true');
    });

    it('takes the mark off a bound when the peak is put right', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      const lower = field('Lowest');
      await retype(user, 'Lowest', '60');
      await user.tab();
      expect(lower).toHaveAttribute('aria-invalid', 'true');

      await retype(user, 'Best guess', '65');

      expect(lower).toHaveAttribute('aria-invalid', 'false');
      expect(alerts()).toEqual([]);
    });

    it('asks about a text that a Czech page read as a number', async () => {
      await act(() => i18n.changeLanguage('cs'));
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      const lower = screen.getByRole('textbox', { name: /^Nejnižší/ });
      await user.clear(lower);
      await user.type(lower, '1,234,5');
      await user.tab();
      expect(alerts()).toEqual(['Tohle není číslo. Zadejte ho například jako 12.5.']);
      await user.clear(lower);
      await user.type(lower, '1,234');
      await user.tab();
      expect(alerts()).toEqual([]);

      await act(() => i18n.changeLanguage('en'));

      expect(alerts()).toEqual([THOUSANDS]);
      expect(lower).toHaveAttribute('aria-invalid', 'true');
    });

    it('judges a told text anew in the other language', async () => {
      const user = userEvent.setup();
      render(<StepEnterOpinion />);
      await retype(user, 'Lowest', '1,234');
      await user.tab();
      expect(alerts()).toEqual([THOUSANDS]);

      // Czech reads it as 1.234, which is a number in order.
      await act(() => i18n.changeLanguage('cs'));

      expect(screen.queryAllByRole('alert')).toEqual([]);
      expect(screen.getByRole('textbox', { name: /^Nejnižší/ })).toHaveAttribute('aria-invalid', 'false');
    });
  });
});
