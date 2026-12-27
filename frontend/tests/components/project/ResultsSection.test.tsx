import { type ComponentProps, useState } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import i18n from '@/i18n';
import { ResultsSection as Section } from '@/components/project';
import {
  createProjectWithRole,
  createOpinion,
  createCalculationResult,
} from '@tests/factories/project';
import { setLanguage } from '@tests/support/reader-settings';

vi.mock('framer-motion', () => framerMotionMock);

vi.mock('@/components/visualizations/CentroidBarChart', () => ({
  CentroidBarChart: ({ scaleMin, scaleMax, scaleUnit }: Record<string, unknown>) => (
    <div data-testid="centroid-chart">{`${scaleMin} to ${scaleMax} ${scaleUnit}`}</div>
  ),
}));

type PageState = 'chart' | 'setChart' | 'showCalculations' | 'setShowCalculations';

/** The section with the state that the project page holds for it. */
const ResultsSection = (props: Omit<ComponentProps<typeof Section>, PageState>) => {
  const [chart, setChart] = useState('landscape');
  const [showCalculations, setShowCalculations] = useState(false);
  return <Section {...props} {...{ chart, setChart, showCalculations, setShowCalculations }} />;
};

const setup = () => {
  const project = createProjectWithRole({ id: 'project-1', name: 'Test Project' });
  const opinions = [createOpinion({ user_id: 'other' })];
  return { project, opinions };
};

/** The line with the lower value, the peak and the upper value in the card of this title. */
const threeValues = (title: string) =>
  screen.getByRole('heading', { name: title }).parentElement!.parentElement!.querySelector<HTMLElement>('.font-mono')!;

const textWithout = (element: HTMLElement, hidden: string) => {
  const copy = element.cloneNode(true) as HTMLElement;
  copy.querySelectorAll(hidden).forEach((part) => part.replaceWith(' '));
  return copy.textContent.replace(/\s+/g, ' ').trim();
};
const heardText = (element: HTMLElement) => textWithout(element, '[aria-hidden="true"]');
const shownText = (element: HTMLElement) => textWithout(element, '.sr-only');

describe('ResultsSection - Empty State', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows "no results" message when no opinions', () => {
    const { project } = setup();

    render(<ResultsSection result={null} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={[]} />);

    expect(screen.getByText(/results will appear once experts submit/i)).toBeInTheDocument();
  });

  it('shows an error with a retry, not the empty state, when the result request failed', async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    const { project, opinions } = setup();

    render(
      <ResultsSection
        result={null}
        project={project}
        showIndividual={false}
        setShowIndividual={vi.fn()}
        opinions={opinions}
        loadFailed
        onRetry={onRetry}
      />
    );

    expect(screen.getByRole('alert')).toHaveTextContent('Results could not be loaded.');
    expect(screen.queryByText(/results will appear once experts submit/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('keeps showing the result when a refetch failed but a result is cached', () => {
    const { project, opinions } = setup();

    render(
      <ResultsSection
        result={createCalculationResult()}
        project={project}
        showIndividual={false}
        setShowIndividual={vi.fn()}
        opinions={opinions}
        loadFailed
        onRetry={vi.fn()}
      />
    );

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('Best Compromise')).toBeInTheDocument();
  });
});

describe('ResultsSection - agreement scale', () => {
  const renderResult = (overrides: Parameters<typeof createCalculationResult>[0]) => {
    const { project, opinions } = setup();
    render(
      <ResultsSection
        result={createCalculationResult(overrides)}
        project={project}
        showIndividual={false}
        setShowIndividual={vi.fn()}
        opinions={opinions}
      />
    );
  };

  const NOT_AGREEMENT =
    'This does not say whether the experts agree with each other: a group in which half answer 0 and half 100 gets "Neutral" (50).';

  it.each([
    [0, 'Strongly disagree'],
    [25, 'Rather disagree'],
    [50, 'Neutral'],
    [75, 'Rather agree'],
    [100, 'Strongly agree'],
  ])('names the closest step for the value %i and advises nothing', (value, step) => {
    // The page keys its text on the number, and does not show the API's English text.
    renderResult({
      likert_value: value,
      likert_decision: 'server decision text',
    });

    const sentence = screen.getByText(`On the agreement scale the result is closest to "${step}" (${value}).`);
    expect(sentence.parentElement?.children).toHaveLength(2);
    expect(sentence.nextElementSibling).toHaveTextContent(NOT_AGREEMENT);
    expect(screen.queryByText(/server|policy|verdict/i)).not.toBeInTheDocument();
  });

  it('names both steps for a result exactly between them', () => {
    renderResult({ likert_value: 25, likert_upper_value: 50, likert_decision: 'x' });

    expect(
      screen.getByText(
        'On the agreement scale the result lies exactly between "Rather disagree" (25) and "Neutral" (50).'
      )
    ).toBeInTheDocument();
    expect(screen.getByText(NOT_AGREEMENT)).toBeInTheDocument();
    expect(screen.queryByText(/closest/)).not.toBeInTheDocument();
  });

  it('names the one step an API without the second field sends', () => {
    renderResult({ likert_value: 25, likert_upper_value: undefined, likert_decision: 'x' });

    expect(screen.getByText(/closest to "Rather disagree" \(25\)/)).toBeInTheDocument();
  });

  it.each([
    [null, 'Na škále souhlasu je výsledek nejblíže stupni „Spíše nesouhlasím“ (25).'],
    [50, 'Na škále souhlasu leží výsledek přesně mezi stupni „Spíše nesouhlasím“ (25) a „Neutrální“ (50).'],
  ])('says it in Czech when the interface language is Czech (upper step %s)', async (upper, sentence) => {
    await act(async () => {
      await i18n.changeLanguage('cs');
    });

    try {
      renderResult({ likert_value: 25, likert_upper_value: upper, likert_decision: 'x' });

      expect(screen.getByText(sentence)).toBeInTheDocument();
      expect(
        screen.getByText(
          'Neříká to, zda se experti mezi sebou shodují: skupina, ve které polovina odpoví 0 a polovina 100, dostane „Neutrální“ (50).'
        )
      ).toBeInTheDocument();
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('says nothing about a step when the project is not on the agreement scale', () => {
    renderResult({ likert_value: null, likert_decision: null });

    expect(screen.queryByText(/agreement scale/)).not.toBeInTheDocument();
    expect(screen.queryByText(NOT_AGREEMENT)).not.toBeInTheDocument();
  });
});

describe('ResultsSection - Results Display', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('displays calculation results when available', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('Best Compromise')).toBeInTheDocument();
  });

  it('shows the level the server sent, not one it recomputes', () => {
    // max_error=2.5 on a 0-100 scale would read as high if this component still did
    // the arithmetic. The server says low, and the server is the one place the rule
    // lives now — so low is what must appear.
    const { project, opinions } = setup();
    const result = createCalculationResult({ max_error: 2.5, agreement_level: 'low' });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('Low Confidence')).toBeInTheDocument();
    expect(screen.queryByText('High Confidence')).not.toBeInTheDocument();
  });

  it('toggles individual opinions visibility via checkbox', async () => {
    const user = userEvent.setup();
    const { project, opinions } = setup();
    const result = createCalculationResult();
    const setShowIndividual = vi.fn();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={setShowIndividual} opinions={opinions} />);

    // The checkbox lives on the Triangle tab, which is no longer the default.
    await user.click(screen.getByRole('tab', { name: /triangle/i }));

    const checkbox = screen.getByRole('checkbox', { name: /individual/i });
    expect(checkbox).not.toBeChecked();

    await user.click(checkbox);
    expect(setShowIndividual).toHaveBeenCalledWith(true);
  });

  it.each([
    { language: 'en', name: 'Maximum error as a share of the scale' },
    { language: 'cs', name: 'Maximální chyba jako podíl škály' },
  ])('names the error bar and tells its value ($language)', async ({ language, name }) => {
    const { opinions } = setup();
    const project = createProjectWithRole({ scale_min: 0, scale_max: 50 });
    await i18n.changeLanguage(language);
    try {
      render(<ResultsSection result={createCalculationResult({ max_error: 2.5 })} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

      expect(screen.getByRole('progressbar', { name })).toHaveAttribute('aria-valuenow', '5');
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('keeps the value of the error bar within the scale', () => {
    const { opinions } = setup();
    const project = createProjectWithRole({ scale_min: 0, scale_max: 10 });

    render(<ResultsSection result={createCalculationResult({ max_error: 25 })} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
  });

  it("gives the centroid chart the project's scale", async () => {
    const { opinions } = setup();
    const project = createProjectWithRole({ scale_min: -5, scale_max: 40, scale_unit: 'points' });

    render(<ResultsSection result={createCalculationResult()} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);
    await userEvent.setup().click(screen.getByRole('tab', { name: /centroid/i }));

    expect(screen.getByTestId('centroid-chart')).toHaveTextContent('-5 to 40 points');
  });

  it('renders visualization tabs (Landscape, Triangle, and Centroid)', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByRole('tab', { name: /landscape/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /triangle/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /centroid/i })).toBeInTheDocument();
  });

  it('defaults the visualization to the Landscape tab', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByRole('tab', { name: /landscape/i })).toHaveAttribute('data-state', 'active');
    // Landscape-only content (its "Expert" legend entry) is visible without clicking anything.
    expect(screen.getByText('Expert')).toBeInTheDocument();
  });

  it('labels the show-individual checkbox with a generated id, not a hardcoded one', async () => {
    const user = userEvent.setup();
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);
    await user.click(screen.getByRole('tab', { name: /triangle/i }));

    // The label/checkbox association still works ...
    const checkbox = screen.getByRole('checkbox', { name: /individual/i });
    // ... but the collision-prone hardcoded id is gone (it duplicated when the
    // section was mounted for both the desktop and mobile layouts at once).
    expect(document.querySelector('#showIndividual')).toBeNull();
    expect(checkbox.id).not.toBe('showIndividual');
    expect(checkbox.id).not.toBe('');
  });

  it('keeps the arithmetic mean and median values on a single non-wrapping line', async () => {
    const user = userEvent.setup();
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    // Mean/median live behind the collapsed-by-default "Supporting calculations" trigger.
    await user.click(screen.getByRole('button', { name: /supporting calculations/i }));

    // Factory values: arithmetic_mean 32 | 50 | 70, median 38 | 54 | 66.
    const meanValue = threeValues('Arithmetic Mean (Γ)');
    const medianValue = threeValues('Median (Ω)');
    expect(shownText(meanValue)).toBe('32.00 | 50.00 | 70.00');
    expect(shownText(medianValue)).toBe('38.00 | 54.00 | 66.00');
    for (const el of [meanValue, medianValue]) {
      expect(el).toHaveClass('whitespace-nowrap');
      expect(el).toHaveClass('tabular-nums');
    }
  });

  it('labels the best compromise card with a result badge', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('Best Compromise')).toBeInTheDocument();
    expect(screen.getByText('Result')).toBeInTheDocument();
  });
});

describe('ResultsSection - Supporting Calculations', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('collapses the mean/median cards by default', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    const trigger = screen.getByRole('button', { name: /supporting calculations/i });
    expect(trigger).toHaveAttribute('data-state', 'closed');
    expect(screen.queryByRole('heading', { name: 'Arithmetic Mean (Γ)' })).not.toBeInTheDocument();
  });

  it('reveals the mean/median cards once the trigger is expanded', async () => {
    const user = userEvent.setup();
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    const trigger = screen.getByRole('button', { name: /supporting calculations/i });
    await user.click(trigger);

    expect(trigger).toHaveAttribute('data-state', 'open');
    expect(shownText(threeValues('Arithmetic Mean (Γ)'))).toBe('32.00 | 50.00 | 70.00');
    expect(shownText(threeValues('Median (Ω)'))).toBe('38.00 | 54.00 | 66.00');
  });

  it.each([
    ['en', ['Arithmetic Mean (Γ)', 'Median (Ω)'], ['Lower', 'Peak', 'Upper']],
    ['cs', ['Aritmetický průměr (Γ)', 'Medián (Ω)'], ['Dolní', 'Vrchol', 'Horní']],
  ] as const)('tells a screen reader which value is which, in %s', async (language, titles, names) => {
    await setLanguage(language);
    const { project, opinions } = setup();
    render(<ResultsSection result={createCalculationResult()} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);
    await userEvent.click(screen.getByRole('button', { expanded: false }));

    const [mean, median] = titles.map((title) => heardText(threeValues(title)));
    expect(mean).toBe(`${names[0]}: 32.00 ${names[1]}: 50.00 ${names[2]}: 70.00`);
    expect(median).toBe(`${names[0]}: 38.00 ${names[1]}: 54.00 ${names[2]}: 66.00`);
  });
});

describe('ResultsSection - Best Compromise Hero', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('leads with the centroid and error margin as the hero value', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    // Factory defaults: best_compromise centroid 51.67, max_error 2.5.
    expect(screen.getByText('51.67')).toBeInTheDocument();
    expect(screen.getByText('± 2.50')).toBeInTheDocument();
  });

  it('shows the agreement level as a confidence pill next to the hero value', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ max_error: 2.5 });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('High Confidence')).toBeInTheDocument();
  });

  it('shows a moderate confidence pill for medium error', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ agreement_level: 'moderate' });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('Moderate Confidence')).toBeInTheDocument();
  });

  it('shows a low confidence pill for high error', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ agreement_level: 'low' });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('Low Confidence')).toBeInTheDocument();
  });

  it.each([
    ['high', 'Vysoká spolehlivost'],
    ['moderate', 'Střední spolehlivost'],
    ['low', 'Nízká spolehlivost'],
  ] as const)('writes the %s confidence pill as one Czech phrase', async (level, phrase) => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ agreement_level: level });
    await act(async () => {
      await i18n.changeLanguage('cs');
    });

    try {
      render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

      expect(screen.getByText(phrase)).toBeInTheDocument();
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('keeps lower/peak/upper as a secondary range row below the hero value', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    // Factory defaults: best_compromise lower 35, peak 52, upper 68.
    for (const name of ['Lower', 'Peak', 'Upper']) expect(screen.getByText(name)).toBeInTheDocument();
    expect(screen.getByText('35.00')).toBeInTheDocument();
    expect(screen.getByText('52.00')).toBeInTheDocument();
    expect(screen.getByText('68.00')).toBeInTheDocument();
  });
});

describe('ResultsSection - Confidence Card', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('names the heading Maximum error, keeping the Delta_max suffix', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('Maximum error')).toBeInTheDocument();
    expect(screen.getByText('(Δmax)')).toBeInTheDocument();
    expect(screen.queryByText('Confidence')).not.toBeInTheDocument();
  });

  it('explains what the confidence score means', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult();

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(
      screen.getByText(/half the distance between the mean and the median\. it does not say whether the experts agree with each other/i)
    ).toBeInTheDocument();
  });

  it('keeps the Delta_max number visible', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ max_error: 2.5 });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('2.50')).toBeInTheDocument();
  });

  it('does not put an agreement badge beside the Delta_max number', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ max_error: 2.5, agreement_level: 'high' });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.queryByText(/agreement/i)).not.toBeInTheDocument();
    expect(screen.getByText('High Confidence')).toBeInTheDocument();
  });

  it('keeps the experts count unchanged', () => {
    const { project, opinions } = setup();
    const result = createCalculationResult({ max_error: 2.5, num_experts: 5 });

    render(<ResultsSection result={result} project={project} showIndividual={false} setShowIndividual={vi.fn()} opinions={opinions} />);

    expect(screen.getByText('5')).toBeInTheDocument();
  });
});
