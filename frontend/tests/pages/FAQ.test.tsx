import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock, unauthenticatedAuthMock, expectSectionIds, getGithubLinks } from '@tests/utils';
import FAQ from '@/pages/FAQ';
import i18n from '@/i18n';
import faqCs from '@/i18n/locales/cs/faq.json';
import faqEn from '@/i18n/locales/en/faq.json';

vi.mock('@/contexts/AuthContext', () => unauthenticatedAuthMock);

vi.mock('framer-motion', () => framerMotionMock);

describe('FAQ', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('renders page heading', () => {
    render(<FAQ />);

    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
  });

  it('renders 5 category sections', () => {
    render(<FAQ />);

    // The sixth heading is the call to action below the categories.
    expect(within(screen.getByRole('main')).getAllByRole('heading', { level: 2 })).toHaveLength(6);
  });

  it('sidebar nav has 5 category buttons', () => {
    render(<FAQ />);

    const nav = screen.getByRole('navigation', { name: /categories|kategorie/i });
    const buttons = within(nav).getAllByRole('button');
    expect(buttons).toHaveLength(5);
  });

  it('accordion items render question text', () => {
    render(<FAQ />);

    // Accordion triggers are buttons inside the main content (not sidebar nav)
    const nav = screen.getByRole('navigation', { name: /categories|kategorie/i });
    const allButtons = screen.getAllByRole('button');
    const navButtons = within(nav).getAllByRole('button');
    // Accordion triggers = all buttons minus nav buttons
    const accordionTriggers = allButtons.filter((btn) => !navButtons.includes(btn));
    expect(accordionTriggers.length).toBeGreaterThan(0);
  });

  it('CTA section with link to /docs', () => {
    render(<FAQ />);

    const docsLinks = screen.getAllByRole('link', { name: /documentation|dokumentace/i });
    const docsLink = docsLinks.find((link) => link.getAttribute('href') === '/docs');
    expect(docsLink).toBeDefined();
  });

  it('main content area has id="main-content"', () => {
    render(<FAQ />);

    const main = screen.getByRole('main');
    expect(main).toHaveAttribute('id', 'main-content');
  });

  it('clicking sidebar button does not throw', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'scrollTo').mockImplementation(() => {});

    render(<FAQ />);

    const nav = screen.getByRole('navigation', { name: /categories|kategorie/i });
    const buttons = within(nav).getAllByRole('button');

    await user.click(buttons[0]);

    expect(buttons[0]).toBeInTheDocument();

    vi.restoreAllMocks();
  });

  it('CTA section has GitHub external link', () => {
    render(<FAQ />);

    const githubLinks = getGithubLinks();
    expect(githubLinks.length).toBeGreaterThan(0);

    for (const link of githubLinks) {
      expect(link).toHaveAttribute('target', '_blank');
    }
  });

  it('renders all category sections with IDs', () => {
    const { container } = render(<FAQ />);

    expectSectionIds(container, ['method', 'fuzzyNumbers', 'results', 'application', 'troubleshooting']);
  });

  it.each([
    [
      'en',
      'What input formats are supported?',
      'One format: a fuzzy triangular number. It has three values, Lower, Peak and Upper: the lowest value you would accept, the one you prefer most, and the highest. If you are certain, enter the same value in all three fields. A Likert scale input is not available yet.',
    ],
    [
      'cs',
      'Jaké vstupní formáty jsou podporovány?',
      'Jeden formát: fuzzy trojúhelníkové číslo. Tvoří ho tři hodnoty, Dolní, Vrchol a Horní: nejnižší hodnota, kterou byste přijali, ta, kterou považujete za nejvhodnější, a nejvyšší. Pokud jste si jisti, zadejte do všech tří polí stejnou hodnotu. Zadávání na Likertově škále zatím není k dispozici.',
    ],
  ])('input formats answer describes the one triangular format (%s)', async (language, question, answer) => {
    const user = userEvent.setup();
    await i18n.changeLanguage(language);

    render(<FAQ />);
    await user.click(screen.getByRole('button', { name: question }));

    expect(screen.getByText(answer)).toBeInTheDocument();
  });

  it.each([
    [
      'en',
      'Why aren\'t results showing?',
      'Results appear as soon as the project has at least one opinion. If none are showing, no expert has saved an opinion yet.',
    ],
    [
      'cs',
      'Proč se nezobrazují výsledky?',
      'Výsledky se zobrazí, jakmile má projekt alespoň jeden názor. Pokud se nezobrazují, žádný expert zatím svůj názor neuložil.',
    ],
    [
      'en',
      'How do I edit my opinion?',
      'Open the project page, change your values and click \'Update Opinion\'. The result is recalculated right away.',
    ],
    [
      'cs',
      'Jak upravím svůj názor?',
      'Otevřete stránku projektu, změňte své hodnoty a klikněte na \'Aktualizovat názor\'. Výsledek se ihned přepočítá.',
    ],
    [
      'en',
      'Why can\'t I see the invitation?',
      'Make sure you\'re signed in with the email address the invitation was created for. The invitation is not sent by email: it appears in your \'Invitations\' tab. Only someone who already has an account can be invited, so if you registered after the organizer tried, ask them to invite you again.',
    ],
    [
      'cs',
      'Proč nevidím pozvánku?',
      'Ujistěte se, že jste přihlášeni pod e-mailovou adresou, pro kterou byla pozvánka vytvořena. Pozvánka se neposílá e-mailem: objeví se v záložce \'Pozvánky\'. Pozvat lze jen toho, kdo už má účet. Pokud jste se zaregistrovali až poté, co se vás organizátor projektu pokusil pozvat, požádejte ho, aby vás pozval znovu.',
    ],
    [
      'en',
      'When should I use BeCoMe?',
      'BeCoMe is ideal for group decision-making scenarios, especially when experts have contradicting opinions or when you need a compromise quickly while preserving uncertainty information.',
    ],
    [
      'cs',
      'Kdy mám použít BeCoMe?',
      'BeCoMe je ideální pro scénáře skupinového rozhodování, zejména když mají experti protichůdné názory nebo když potřebujete rychle najít kompromis při zachování informace o nejistotě.',
    ],
  ])('answer matches what the application does (%s: %s)', async (language, question, answer) => {
    const user = userEvent.setup();
    await i18n.changeLanguage(language);

    render(<FAQ />);
    await user.click(screen.getByRole('button', { name: question }));

    expect(screen.getByText(answer)).toBeInTheDocument();
  });
});

type Entry = { question: string; answer: string };

const entriesOf = (faq: typeof faqEn): Entry[] =>
  [faq.method, faq.fuzzyNumbers, faq.results, faq.application, faq.troubleshooting]
    .flatMap((category) => Object.values(category))
    .filter((entry): entry is Entry => typeof entry !== 'string');

const lastOf = (entries: Entry[]) => entries[entries.length - 1];

describe('FAQ answers', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  const boxOf = ({ answer }: Entry) => screen.getByText(answer).parentElement as HTMLElement;
  const questionOf = ({ question }: Entry) => screen.getByRole('button', { name: question });
  const expectClosed = (entry: Entry) => expect(boxOf(entry)).toHaveAttribute('hidden', 'until-found');
  const expectOpen = (entry: Entry) => expect(boxOf(entry)).not.toHaveAttribute('hidden');

  it.each([
    ['en', faqEn],
    ['cs', faqCs],
  ])('are all in the page while closed, with no region of their own (%s)', async (language, faq) => {
    await i18n.changeLanguage(language);

    render(<FAQ />);

    const entries = entriesOf(faq);
    expect(entries.length).toBeGreaterThan(0);
    for (const entry of entries) {
      expectClosed(entry);
      expect(screen.queryByRole('region', { name: entry.question, hidden: true })).not.toBeInTheDocument();
    }
  });

  it('open one at a time within a category and close on a second click', async () => {
    const user = userEvent.setup();
    const [first, second] = entriesOf(faqEn);
    const elsewhere = lastOf(entriesOf(faqEn));

    render(<FAQ />);
    await user.click(questionOf(elsewhere));
    await user.click(questionOf(first));

    expectOpen(first);
    expectClosed(second);
    expect(screen.getByRole('region', { name: first.question })).toHaveTextContent(first.answer);

    await user.click(questionOf(second));

    expectClosed(first);
    expectOpen(second);
    expectOpen(elsewhere);
    expect(screen.queryByRole('region', { name: first.question, hidden: true })).not.toBeInTheDocument();

    await user.click(questionOf(second));

    expectClosed(second);
  });

  it('stay as they are through a rerender, a language change and another round', async () => {
    const user = userEvent.setup();
    const [first, second] = entriesOf(faqEn);
    const [prvni, druha] = entriesOf(faqCs);

    const { rerender } = render(<FAQ />);
    await user.click(questionOf(first));
    rerender(<FAQ />);

    expectOpen(first);
    expectClosed(second);

    await act(() => i18n.changeLanguage('cs'));

    expectOpen(prvni);
    expectClosed(druha);

    await user.click(questionOf(prvni));
    rerender(<FAQ />);
    expectClosed(prvni);

    await user.click(questionOf(prvni));
    expectOpen(prvni);
  });

  it('open when the browser finds a text in a closed one', () => {
    const entry = lastOf(entriesOf(faqEn));
    render(<FAQ />);
    const box = boxOf(entry);

    act(() => {
      screen.getByText(entry.answer).dispatchEvent(new Event('beforematch', { bubbles: true }));
      // The browser scrolls to the match as soon as the event returns.
      expect(box).not.toHaveAttribute('hidden');
    });

    expect(questionOf(entry)).toHaveAttribute('aria-expanded', 'true');
  });
});
