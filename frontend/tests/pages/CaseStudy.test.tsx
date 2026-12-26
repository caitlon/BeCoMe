import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, within } from '@testing-library/react';
import { render, framerMotionMock, unauthenticatedAuthMock } from '@tests/utils';
import CaseStudy from '@/pages/CaseStudy';
import { caseStudies } from '@/data/caseStudies';
import i18n from '@/i18n';
import { setLanguage } from '@tests/support/reader-settings';

const { mockParams } = vi.hoisted(() => ({
  mockParams: { value: { id: 'budget' } },
}));

vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useParams: () => mockParams.value,
    useLocation: () => ({ pathname: `/case-studies/${mockParams.value.id}`, search: '', hash: '', state: null, key: 'default' }),
  };
});

vi.mock('@/contexts/AuthContext', () => unauthenticatedAuthMock);

vi.mock('framer-motion', () => framerMotionMock);

describe('CaseStudy - Budget', () => {
  beforeEach(() => {
    mockParams.value = { id: 'budget' };
  });

  it('renders case study title for valid ID', () => {
    render(<CaseStudy />);

    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  });

  it('titles every card with a heading of level 2', () => {
    render(<CaseStudy />);

    const titles = within(screen.getByRole('main'))
      .getAllByRole('heading', { level: 2 })
      .map((heading) => heading.textContent?.trim());
    expect(titles.slice(0, -1)).toEqual([
      'Question', 'Context', 'Expert Opinions', 'Results', 'Interpretation', 'Opinion Distribution',
    ]);
    // Each card has one, and the last is the call to action.
    expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(1);
  });

  it('shows "Create Account" linking to /register in the call to action', () => {
    render(<CaseStudy />);

    const cta = within(screen.getByRole('main')).getByRole('link', { name: 'Create Account' });
    expect(cta).toHaveAttribute('href', '/register');
  });

  it('renders expert count and data type', () => {
    render(<CaseStudy />);

    // The "22 experts" span uses font-mono
    expect(screen.getByText(/22\s+experts/i)).toBeInTheDocument();
    expect(screen.getByText(/interval scale/i)).toBeInTheDocument();
  });

  it('renders question in blockquote', () => {
    const { container } = render(<CaseStudy />);

    const blockquote = container.querySelector('blockquote');
    expect(blockquote).toBeInTheDocument();
    expect(blockquote?.textContent).toBeTruthy();
  });

  it('renders results card with best compromise', () => {
    render(<CaseStudy />);

    expect(screen.getByText('48.03')).toBeInTheDocument();
  });

  it('renders opinion table with expert rows', () => {
    render(<CaseStudy />);

    const table = screen.getByRole('table', { name: 'Expert Opinions: COVID-19 Budget Support' });
    expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Role',
      'Lower Limit',
      'Best Proposal',
      'Upper Limit',
    ]);

    // Budget case has 22 experts
    const rows = table.querySelectorAll('tbody tr');
    expect(rows.length).toBe(22);
    expect(Array.from(rows[0].children, (cell) => cell.textContent)).toEqual(['Chairman', '40', '70', '90']);
    expect(within(table).getAllByRole('rowheader')).toHaveLength(22);
    expect(within(rows[0] as HTMLElement).getByRole('rowheader', { name: 'Chairman' })).toBeInTheDocument();
  });

  it('main content area has id="main-content"', () => {
    render(<CaseStudy />);

    const main = screen.getByRole('main');
    expect(main).toHaveAttribute('id', 'main-content');
  });
});

describe('CaseStudy - Pendlers (Likert)', () => {
  beforeEach(() => {
    mockParams.value = { id: 'pendlers' };
  });

  it('renders Likert scale label instead of interval scale', () => {
    render(<CaseStudy />);

    expect(screen.getAllByText(/likert scale/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/interval scale/i)).not.toBeInTheDocument();
  });

  it('renders Likert table with Value and Label columns', () => {
    render(<CaseStudy />);

    const table = screen.getByRole('table');
    const headers = within(table).getAllByRole('columnheader');
    const headerTexts = headers.map(h => h.textContent?.trim());
    expect(headerTexts).toContain('Value');
    expect(headerTexts).toContain('Label');
  });

  it('renders LikertRow with value and localized label', () => {
    render(<CaseStudy />);

    const table = screen.getByRole('table');
    const rows = table.querySelectorAll('tbody tr');
    expect(rows.length).toBe(22);

    // First row: Chairman, value 75 => "Rather Agree" (62.5-87.5)
    expect(within(rows[0] as HTMLElement).getByRole('rowheader', { name: 'Chairman' })).toBeInTheDocument();
    expect(rows[0].textContent).toContain('75');
    expect(rows[0].textContent).toContain('Rather Agree');
  });

  it('renders LikertInterpretation in results card', () => {
    render(<CaseStudy />);

    // bestCompromise = 30.68 => "Rather Disagree" (12.5-37.5)
    const interpHeading = screen.getByText(/likert interpretation/i);
    expect(interpHeading).toBeInTheDocument();
    // LikertInterpretation renders heading + label as siblings inside a wrapper div
    const interpWrapper = interpHeading.parentElement!;
    expect(interpWrapper.textContent).toContain('Rather Disagree');
  });

  it('does NOT render opinion distribution for Likert data', () => {
    render(<CaseStudy />);

    expect(screen.queryByText(/opinion distribution/i)).not.toBeInTheDocument();
  });
});

describe('CaseStudy - illustrative data note', () => {
  afterEach(() => {
    mockParams.value = { id: 'budget' };
  });

  it.each(['budget', 'pendlers'])('shows the note on the %s page', (id) => {
    mockParams.value = { id };
    render(<CaseStudy />);

    expect(screen.getByText(/illustrative fictional data/i)).toBeInTheDocument();
  });

  it('does not show the note on the floods page', () => {
    mockParams.value = { id: 'floods' };
    render(<CaseStudy />);

    expect(screen.queryByText(/illustrative fictional data/i)).not.toBeInTheDocument();
  });

  it('places the note after the description in reading order', () => {
    mockParams.value = { id: 'budget' };
    render(<CaseStudy />);

    const description = screen.getByText(/high-ranking government officials/i);
    const note = screen.getByText(/illustrative fictional data/i);
    expect(description.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each(['budget', 'pendlers'])('shows the Czech note on the %s page', async (id) => {
    await i18n.changeLanguage('cs');
    try {
      mockParams.value = { id };
      const { unmount } = render(<CaseStudy />);

      expect(screen.getByText(/ilustrativní fiktivní data/i)).toBeInTheDocument();

      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('does not show the Czech note on the floods page', async () => {
    await i18n.changeLanguage('cs');
    try {
      mockParams.value = { id: 'floods' };
      const { unmount } = render(<CaseStudy />);

      expect(screen.queryByText(/ilustrativní fiktivní data/i)).not.toBeInTheDocument();

      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });
});

describe('CaseStudy - Opinion Distribution', () => {
  beforeEach(() => {
    mockParams.value = { id: 'budget' };
  });

  it('draws a bar with a visible role for every expert', () => {
    render(<CaseStudy />);

    const labels = screen
      .getAllByTestId('opinion-bar')
      .map((bar) => bar.querySelector('[aria-hidden="true"]:not(.sr-only)')?.textContent);
    expect(labels).toHaveLength(22);
    expect(labels).toEqual(caseStudies.find(({ id }) => id === 'budget')!.opinions.map(({ role }) => role));
  });

  it('puts the range and the best proposal at their places on the scale', () => {
    render(<CaseStudy />);

    // First budget opinion is the Chairman: 40 to 90, best proposal 70, on a scale of 0 to 100
    const [range, peak] = Array.from(
      screen.getAllByTestId('opinion-bar')[0].querySelectorAll<HTMLElement>('[style]'),
    );
    expect(range).toHaveStyle({ left: '40%', width: '50%' });
    expect(peak).toHaveStyle({ left: '70%' });
    // The dot is centred on its value, not started from it
    expect(peak).toHaveClass('-translate-x-1/2');
  });

  it('says what the dot and the band mean', () => {
    render(<CaseStudy />);

    const figure = screen.getByRole('figure');
    expect(within(figure).getByText('Best Proposal')).toBeInTheDocument();
    expect(within(figure).getByText('Lower to upper limit')).toBeInTheDocument();
  });

  it('wraps the bar chart in a figure with an sr-only figcaption', () => {
    render(<CaseStudy />);

    const figure = screen.getByRole('figure');
    const caption = figure.querySelector('figcaption');
    expect(caption).toBeInTheDocument();
    expect(caption).toHaveClass('sr-only');
    expect(caption?.textContent).toBeTruthy();
  });

  it('gives each opinion bar an sr-only description with role and range', () => {
    render(<CaseStudy />);

    const bars = screen.getAllByTestId('opinion-bar');
    // First budget opinion is the Chairman: bestProposal 70, lowerLimit 40, upperLimit 90
    const description = bars[0].querySelector('.sr-only');
    expect(description).toBeInTheDocument();
    expect(description?.textContent).toMatch(/chairman/i);
    expect(description?.textContent).toMatch(/40/);
    expect(description?.textContent).toMatch(/90/);
  });
});

describe('CaseStudy - document title', () => {
  afterEach(() => {
    mockParams.value = { id: 'budget' };
    document.title = '';
  });

  it('names the study in the tab title', () => {
    mockParams.value = { id: 'budget' };
    render(<CaseStudy />);

    expect(document.title).toBe('Case Study: COVID-19 Budget Support - BeCoMe');
  });

  it('gives each study its own tab title', () => {
    mockParams.value = { id: 'floods' };
    render(<CaseStudy />);
    const floodsTitle = document.title;

    mockParams.value = { id: 'pendlers' };
    render(<CaseStudy />);

    expect(document.title).not.toBe(floodsTitle);
  });

  it('uses the Czech study title in the Czech interface', async () => {
    await i18n.changeLanguage('cs');
    try {
      mockParams.value = { id: 'budget' };
      const { unmount } = render(<CaseStudy />);

      expect(document.title).toBe('Případová studie: Podpora rozpočtu COVID-19 - BeCoMe');

      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('keeps the generic title for an unknown id', () => {
    mockParams.value = { id: 'nonexistent' };
    render(<CaseStudy />);

    expect(document.title).toBe('Case Study - BeCoMe');
  });
});

describe('CaseStudy - Not Found', () => {
  beforeEach(() => {
    mockParams.value = { id: 'nonexistent' };
  });

  it('renders not-found state for invalid ID', () => {
    render(<CaseStudy />);

    expect(screen.getByRole('heading', { level: 1, name: '404' })).toBeInTheDocument();
  });

  it('not-found state has link to /', () => {
    render(<CaseStudy />);

    const homeLink = screen.getByRole('link', { name: /back|home|zpět/i });
    expect(homeLink).toHaveAttribute('href', '/');
  });
});

describe('CaseStudy - undefined id', () => {
  beforeEach(() => {
    mockParams.value = { id: undefined } as unknown as { id: string };
  });

  afterEach(() => {
    mockParams.value = { id: 'budget' };
  });

  it('renders not found when id is undefined', () => {
    render(<CaseStudy />);
    expect(screen.getByRole('heading', { level: 1, name: '404' })).toBeInTheDocument();
  });
});

describe('CaseStudy - English words on a Czech page', () => {
  afterEach(() => {
    mockParams.value = { id: 'budget' };
  });

  /** Every text of the page, with the language a screen reader reads it in. */
  function spokenTexts(container: HTMLElement) {
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
    const texts: { text: string; language: string }[] = [];
    while (walker.nextNode()) {
      const text = walker.currentNode.textContent!.trim();
      const language = walker.currentNode.parentElement!.closest('[lang]')?.getAttribute('lang') ?? 'cs';
      if (text) texts.push({ text, language });
    }
    return texts;
  }

  it.each([
    // The table, and in the chart of the budget the label and the hidden sentence of each bar.
    { id: 'budget', unit: 'CZK billion', timesARole: 3, timesTheUnit: 28 },
    { id: 'pendlers', unit: 'agreement %', timesARole: 1, timesTheUnit: 3 },
  ])('marks the roles and the unit of $id, and nothing else', async ({ id, unit, timesARole, timesTheUnit }) => {
    await setLanguage('cs');
    mockParams.value = { id };
    const roles = caseStudies.find((study) => study.id === id)!.opinions.map(({ role }) => role);

    const texts = spokenTexts(render(<CaseStudy />).container);

    const english = texts.filter(({ language }) => language === 'en').map(({ text }) => text);
    expect(english.filter((text) => text === unit)).toHaveLength(timesTheUnit);
    expect(english.filter((text) => roles.includes(text))).toHaveLength(roles.length * timesARole);
    expect(english).toHaveLength(timesTheUnit + roles.length * timesARole);
    const czech = texts.filter(({ language }) => language === 'cs').map(({ text }) => text).join(' ');
    expect(czech).not.toContain(unit);
    expect(czech).not.toContain('Deputy');
  });

  it('leaves the sign % to the language of the page', async () => {
    await setLanguage('cs');
    mockParams.value = { id: 'floods' };

    const texts = spokenTexts(render(<CaseStudy />).container);

    const signs = texts.filter(({ text }) => text === '%');
    expect(signs.length).toBeGreaterThan(0);
    expect(signs.every(({ language }) => language === 'cs')).toBe(true);
  });

  it.each([
    ['en', 'Chairman: range 40 to 90 CZK billion, best proposal 70', 'Distribution of expert opinion ranges on the 0-100 CZK billion scale'],
    ['cs', 'Chairman: rozsah 40 až 90 CZK billion, nejlepší návrh 70', 'Rozložení rozsahů expertních názorů na škále 0-100 CZK billion'],
  ] as const)('keeps the hidden sentences of the chart whole in %s', async (language, bar, caption) => {
    await setLanguage(language);
    mockParams.value = { id: 'budget' };

    render(<CaseStudy />);

    expect(screen.getAllByTestId('opinion-bar')[0].querySelector('.sr-only')?.textContent).toBe(bar);
    expect(screen.getByRole('figure').querySelector('figcaption')?.textContent).toBe(caption);
  });
});
