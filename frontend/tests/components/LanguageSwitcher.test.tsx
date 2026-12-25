import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';
import i18n from '@/i18n';

// Mock i18n with hoisted variables
const { mockI18n, mockChangeLanguage, mockPrepareLanguage, mockToast } = vi.hoisted(() => {
  const changeLanguage = vi.fn();
  return {
    mockChangeLanguage: changeLanguage,
    mockPrepareLanguage: vi.fn(),
    mockToast: vi.fn(),
    mockI18n: {
      resolvedLanguage: 'en',
      language: 'en',
      changeLanguage,
    },
  };
});

// Only the resolvedLanguage/language/changeLanguage trio is faked (so the
// resolvedLanguage-fallback branches below stay easy to drive); `t` stays
// the real hook so the aria-label is checked against the actual translations.
vi.mock('react-i18next', async () => {
  const actual = await vi.importActual<typeof import('react-i18next')>('react-i18next');
  return {
    ...actual,
    useTranslation: (...args: Parameters<typeof actual.useTranslation>) => ({
      ...actual.useTranslation(...args),
      i18n: mockI18n,
    }),
  };
});

vi.mock('@/i18n', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/i18n')>()),
  prepareLanguage: mockPrepareLanguage,
}));
vi.mock('@/hooks/use-toast', () => ({ useToast: () => ({ toast: mockToast }) }));

describe('LanguageSwitcher', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockI18n.resolvedLanguage = 'en';
    mockI18n.language = 'en';
    mockChangeLanguage.mockImplementation((language: string) => {
      mockI18n.resolvedLanguage = language;
      return Promise.resolve();
    });
  });

  it('renders current language label', () => {
    render(<LanguageSwitcher />);

    expect(screen.getByText('EN')).toBeInTheDocument();
  });

  it('has accessible label for switching', () => {
    render(<LanguageSwitcher />);

    const button = screen.getByRole('button');
    expect(button).toHaveAttribute('aria-label', 'EN, switch to Čeština');
  });

  it('starts its accessible name with the visible text', () => {
    render(<LanguageSwitcher />);

    const button = screen.getByRole('button');
    expect(button.getAttribute('aria-label')).toMatch(new RegExp(`^${button.textContent}`));
  });

  it('translates the accessible label when the UI language is Czech', async () => {
    await i18n.changeLanguage('cs');
    try {
      const { unmount } = render(<LanguageSwitcher />);

      const button = screen.getByRole('button');
      expect(button).toHaveAttribute('aria-label', 'EN, přepnout na Čeština');

      // Unmount before reverting the language so the language change below
      // does not re-render this already-asserted component outside act().
      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('starts the Czech accessible name with the visible CS label', async () => {
    mockI18n.resolvedLanguage = 'cs';
    mockI18n.language = 'cs';
    await i18n.changeLanguage('cs');
    try {
      const { unmount } = render(<LanguageSwitcher />);

      const button = screen.getByRole('button');
      expect(button).toHaveTextContent('CS');
      expect(button).toHaveAttribute('aria-label', 'CS, přepnout na English');

      unmount();
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('calls changeLanguage with "cs" when current is "en"', async () => {
    const user = userEvent.setup();
    render(<LanguageSwitcher />);

    await user.click(screen.getByRole('button'));

    expect(mockChangeLanguage).toHaveBeenCalledWith('cs');
  });

  it('says so when the texts of the language did not load', async () => {
    mockChangeLanguage.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<LanguageSwitcher />);

    await user.click(screen.getByRole('button'));

    expect(mockToast).toHaveBeenCalledWith({
      title: 'Something went wrong',
      description: 'The page could not be switched to this language. Reload it to try again.',
      variant: 'destructive',
    });
  });

  it('says nothing when the language has changed', async () => {
    const user = userEvent.setup();
    render(<LanguageSwitcher />);

    await user.click(screen.getByRole('button'));

    expect(mockToast).not.toHaveBeenCalled();
  });

  it('asks for the texts as soon as the pointer or the focus is on it', async () => {
    const user = userEvent.setup();
    render(<LanguageSwitcher />);
    expect(mockPrepareLanguage).not.toHaveBeenCalled();

    await user.hover(screen.getByRole('button'));
    expect(mockPrepareLanguage).toHaveBeenLastCalledWith('cs');

    mockPrepareLanguage.mockClear();
    await user.tab();
    expect(mockPrepareLanguage).toHaveBeenLastCalledWith('cs');
    expect(mockChangeLanguage).not.toHaveBeenCalled();
  });

  it('shows CS and switches to EN when language is Czech', async () => {
    mockI18n.resolvedLanguage = 'cs';
    mockI18n.language = 'cs';

    const user = userEvent.setup();
    render(<LanguageSwitcher />);

    expect(screen.getByText('CS')).toBeInTheDocument();

    await user.click(screen.getByRole('button'));

    expect(mockChangeLanguage).toHaveBeenCalledWith('en');
  });

  it('handles language with region code (e.g., cs-CZ)', async () => {
    mockI18n.resolvedLanguage = 'cs-CZ';
    mockI18n.language = 'cs-CZ';

    render(<LanguageSwitcher />);

    // Should extract "cs" from "cs-CZ" and show CS
    expect(screen.getByText('CS')).toBeInTheDocument();
  });

  it('falls back to i18n.language when resolvedLanguage is undefined', () => {
    mockI18n.resolvedLanguage = undefined as unknown as string;
    mockI18n.language = 'en';

    render(<LanguageSwitcher />);

    expect(screen.getByText('EN')).toBeInTheDocument();
  });

  it('defaults to EN for unknown language codes', () => {
    mockI18n.resolvedLanguage = 'de';
    mockI18n.language = 'de';

    render(<LanguageSwitcher />);

    // Unknown language should default to "en"
    expect(screen.getByText('EN')).toBeInTheDocument();
  });
});
