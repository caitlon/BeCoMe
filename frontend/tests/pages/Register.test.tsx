import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { deferred } from '@tests/support/deferred';
import { listenToTheFocus } from '@tests/support/focus';
import { mockTurnstileReset } from '@tests/support/turnstile-field';
import i18n from '@/i18n';
import Register from '@/pages/Register';
import { HttpError, NetworkError, RateLimitError, ServerError } from '@/lib/errors';

// Registration no longer signs anyone in, so the page calls api.register
// directly instead of going through AuthContext.
const mockApiRegister = vi.fn();
const mockResendVerification = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    register: (data: unknown, language: string, turnstileToken?: string | null) =>
      mockApiRegister(data, language, turnstileToken),
    resendVerification: (email: string, password: string, language: string) =>
      mockResendVerification(email, password, language),
  },
}));

vi.mock('@/components/forms', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/forms')>()),
  TurnstileField: (await import('@tests/support/turnstile-field')).TurnstileFieldStandIn,
}));

// Mock useNavigate so a regression that reintroduces a redirect is caught.
const mockNavigate = vi.fn();
vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

describe('Register', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getEmailInput = () => screen.getByPlaceholderText('you@example.com');
  const getPasswordInput = () => screen.getByPlaceholderText('Min. 12 characters');
  const getConfirmPasswordInput = () => screen.getByPlaceholderText('Confirm your password');
  const getFirstNameInput = () => screen.getByPlaceholderText('John');
  const getLastNameInput = () => screen.getByPlaceholderText('Doe');
  const getSubmitButton = () => screen.getByRole('button', { name: /create account/i });

  const fillValidForm = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'TestPass123!@#');
    await user.type(getConfirmPasswordInput(), 'TestPass123!@#');
    await user.type(getFirstNameInput(), 'John');
    await user.type(getLastNameInput(), 'Doe');
  };

  it('renders registration form with all fields', () => {
    render(<Register />);

    expect(getEmailInput()).toBeInTheDocument();
    expect(getPasswordInput()).toBeInTheDocument();
    expect(getConfirmPasswordInput()).toBeInTheDocument();
    expect(getFirstNameInput()).toBeInTheDocument();
    expect(getLastNameInput()).toBeInTheDocument();
    expect(getSubmitButton()).toBeInTheDocument();
  });

  it('links the terms and the privacy notice under the submit button, with no consent checkbox', () => {
    render(<Register />);

    const terms = screen.getByRole('link', { name: /^Terms ?, opens in new tab$/ });
    const privacy = screen.getByRole('link', { name: /^Privacy notice ?, opens in new tab$/ });

    expect(terms).toHaveAttribute('href', '/terms');
    expect(privacy).toHaveAttribute('href', '/privacy');
    for (const link of [terms, privacy]) {
      expect(link).toHaveAttribute('target', '_blank');
      expect(link.getAttribute('rel')).toContain('noopener');
    }
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });

  it('sets autocomplete attributes so password managers fill the right field', () => {
    render(<Register />);

    expect(getEmailInput()).toHaveAttribute('autocomplete', 'email');
    expect(getPasswordInput()).toHaveAttribute('autocomplete', 'new-password');
    expect(getConfirmPasswordInput()).toHaveAttribute('autocomplete', 'new-password');
    expect(getFirstNameInput()).toHaveAttribute('autocomplete', 'given-name');
    expect(getLastNameInput()).toHaveAttribute('autocomplete', 'family-name');
  });

  it('asks for the email when the empty field is left on blur', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.click(getEmailInput());
    await user.tab();

    expect(await screen.findByText('Email is required')).toBeInTheDocument();
    expect(screen.queryByText('Invalid email address')).not.toBeInTheDocument();
    expect(getEmailInput()).toHaveAttribute('aria-invalid', 'true');
  });

  it('shows validation error for an invalid email format', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getEmailInput(), 'not-an-email');
    await user.tab();

    expect(await screen.findByText('Invalid email address')).toBeInTheDocument();
  });

  it('shows email requirements checklist when email entered', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getEmailInput(), 'test');

    await waitFor(() => {
      expect(screen.getByText(/an @ symbol/i)).toBeInTheDocument();
      expect(screen.getByText(/a domain/i)).toBeInTheDocument();
      expect(screen.getByText(/no spaces/i)).toBeInTheDocument();
    });
  });

  // The inner space keeps the "no spaces" item unmet, so the checklist stays visible
  // (a trailing space would not do: the email input strips it).
  it.each([
    ['a @b.co', 'met'],
    ['a @b', 'not met'],
    ['a @.c', 'not met'],
    ['a @b.', 'not met'],
    ['a b.co', 'not met'],
  ])('marks the domain requirement for %j as %s', async (email, state) => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getEmailInput(), email);

    const item = screen.getByText('A domain (e.g., gmail.com)').parentElement;
    expect(item).toHaveTextContent(`A domain (e.g., gmail.com) ${state}`);
  });

  it('names the e-mail requirements from the field only while they are on the page', async () => {
    const user = userEvent.setup();
    render(<Register />);

    const input = getEmailInput();
    expect(input).not.toHaveAttribute('aria-describedby');

    await user.type(input, 'ada@');

    const checklist = document.getElementById(input.getAttribute('aria-describedby') ?? '');
    expect(checklist).toHaveTextContent('An @ symbol met');
    expect(checklist).toHaveTextContent('A domain (e.g., gmail.com) not met');

    await user.type(input, 'example.com');

    expect(input).not.toHaveAttribute('aria-describedby');
  });

  it('names the error of the address before its requirements', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getEmailInput(), 'ada');
    await user.tab();
    await screen.findByText('Invalid email address');

    const [error, checklist, ...rest] = getEmailInput().getAttribute('aria-describedby')!.split(' ');
    expect(document.getElementById(error)).toHaveTextContent('Invalid email address');
    expect(document.getElementById(checklist)).toHaveTextContent('An @ symbol not met');
    expect(rest).toEqual([]);
  });

  it('shows password requirements checklist when password entered', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'test');

    await waitFor(() => {
      expect(screen.getByText(/at least 12 characters/i)).toBeInTheDocument();
      expect(screen.getByText(/an uppercase letter/i)).toBeInTheDocument();
      expect(screen.getByText(/a lowercase letter/i)).toBeInTheDocument();
      expect(screen.getByText(/a number/i)).toBeInTheDocument();
      expect(screen.getByText(/a special character/i)).toBeInTheDocument();
    });
  });

  it('ties the password requirements to the password field and says which are met', async () => {
    const user = userEvent.setup();
    render(<Register />);

    const input = getPasswordInput();
    expect(input).not.toHaveAttribute('aria-describedby');

    await user.type(input, 'Password');

    expect(getConfirmPasswordInput()).toHaveAttribute('aria-invalid', 'false');
    const checklistId = input.getAttribute('aria-describedby');
    const checklist = document.getElementById(checklistId ?? '');
    expect(checklist).toHaveTextContent('At least 12 characters not met');
    expect(checklist).toHaveTextContent('An uppercase letter (A-Z) met');

    await user.clear(input);
    await user.type(input, 'TestPass123!@#');

    expect(input).not.toHaveAttribute('aria-describedby');
  });

  it('validates password meets 12+ characters requirement', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'Pass1!');
    await user.tab();

    await waitFor(() => {
      const errorElement = document.getElementById('password-error');
      expect(errorElement).toBeInTheDocument();
      expect(errorElement?.textContent).toContain('12 characters');
    });
  });

  it('validates password has uppercase letter', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'password1');
    await user.tab();

    await waitFor(() => {
      const errorElement = document.getElementById('password-error');
      expect(errorElement).toBeInTheDocument();
    });
  });

  it('validates password has lowercase letter', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'PASSWORD1');
    await user.tab();

    await waitFor(() => {
      const errorElement = document.getElementById('password-error');
      expect(errorElement).toBeInTheDocument();
    });
  });

  it('validates password has number', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'Password');
    await user.tab();

    await waitFor(() => {
      const errorElement = document.getElementById('password-error');
      expect(errorElement).toBeInTheDocument();
    });
  });

  it('shows error when passwords do not match', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'TestPass123!@#');
    await user.type(getConfirmPasswordInput(), 'TestPass456!@#');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/passwords must match/i)).toBeInTheDocument();
    });
  });

  it('judges the confirmation anew when the first password is repaired', async () => {
    const user = userEvent.setup();
    render(<Register />);
    await fillValidForm(user);
    await user.type(getPasswordInput(), 'x');
    await user.click(getSubmitButton());
    const mismatch = await screen.findByText('Passwords must match');
    await user.type(getPasswordInput(), 'y');
    expect(screen.getByText('Passwords must match')).toBe(mismatch);
    await user.type(getPasswordInput(), '{Backspace}{Backspace}');
    await waitFor(() => expect(mismatch).not.toBeInTheDocument());
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
  });

  it('leaves an untouched confirmation alone when the password is left', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getPasswordInput(), 'Password');
    await user.tab();

    await waitFor(() => expect(getPasswordInput()).toHaveAttribute('aria-invalid', 'true'));
    expect(getConfirmPasswordInput()).toHaveAttribute('aria-invalid', 'false');
  });

  it('validates first name format', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getFirstNameInput(), 'John123');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/name can only contain letters/i)).toBeInTheDocument();
    });
  });

  it('validates last name format', async () => {
    const user = userEvent.setup();
    render(<Register />);

    await user.type(getLastNameInput(), 'Doe456');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/name can only contain letters/i)).toBeInTheDocument();
    });
  });

  // zod's own length text is English whatever the interface language, so a rule
  // without a message of its own shows it in the Czech interface too.
  it.each([
    ['en', 'first name', getFirstNameInput, 'First name must be at most 100 characters'],
    ['cs', 'first name', getFirstNameInput, 'Jméno může mít maximálně 100 znaků'],
    ['en', 'last name', getLastNameInput, 'Last name must be at most 100 characters'],
    ['cs', 'last name', getLastNameInput, 'Příjmení může mít maximálně 100 znaků'],
  ])(
    'shows the translated message in %s for the %s over the length limit',
    async (language, _field, getInput, expected) => {
      const user = userEvent.setup();
      render(<Register />);
      const input = getInput();
      await act(async () => {
        await i18n.changeLanguage(language);
      });

      try {
        await user.click(input);
        await user.paste('a'.repeat(101));
        await user.tab();

        expect(await screen.findByText(expected)).toBeInTheDocument();
        expect(screen.queryByText(/too big|expected string/i)).not.toBeInTheDocument();
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    }
  );

  it('marks every field as required', () => {
    render(<Register />);

    for (const input of [
      getEmailInput(),
      getPasswordInput(),
      getConfirmPasswordInput(),
      getFirstNameInput(),
      getLastNameInput(),
    ]) {
      expect(input).toHaveAttribute('required');
    }
  });

  it.each([
    ['en', 'Fields marked * are required.'],
    ['cs', 'Pole označená * jsou povinná.'],
  ])('says in %s what the star in the labels means', async (language, note) => {
    render(<Register />);

    try {
      await act(async () => {
        await i18n.changeLanguage(language);
      });

      expect(screen.getByText(note)).toBeInTheDocument();
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('shows what is missing on an empty press, and judges a confirmation filled first', async () => {
    const user = userEvent.setup();
    render(<Register />);
    const heard = listenToTheFocus();

    await user.click(getSubmitButton());

    expect(
      await screen.findByText("This form can't be sent yet. Check the 5 fields marked above.")
    ).toBeInTheDocument();
    expect(getEmailInput()).toHaveFocus();
    expect(heard[heard.length - 1]).toBe('Email is required');
    for (const message of [
      'Password is required',
      'First name is required',
      'Last name is required',
    ]) {
      expect(screen.getByText(message)).toBeInTheDocument();
    }
    expect(document.getElementById('password-error')).toHaveTextContent('At least 12 characters');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockApiRegister).not.toHaveBeenCalled();
    await user.type(getConfirmPasswordInput(), 'TestPass123!@#');
    await user.type(getPasswordInput(), 'TestPass123!@#');
    expect(await screen.findByText(/check the 3 fields/i)).toBeInTheDocument();
  });

  // Submitted through the form, not the button: the button ignores clicks while it is loading.
  it('sends one registration when the form is submitted twice in a row', async () => {
    const user = userEvent.setup();
    mockApiRegister.mockImplementation(() => new Promise(() => {}));
    render(<Register />);
    await fillValidForm(user);

    const form = getSubmitButton().closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockApiRegister).toHaveBeenCalled());
    expect(mockApiRegister).toHaveBeenCalledOnce();
  });

  it('shows loading state during submission', async () => {
    const user = userEvent.setup();
    mockApiRegister.mockImplementation(() => new Promise(() => {}));

    render(<Register />);
    await fillValidForm(user);
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/creating account/i)).toBeInTheDocument();
    });
  });

  it('shows the check-your-inbox state on success and does not navigate to /projects', async () => {
    const user = userEvent.setup();
    mockApiRegister.mockResolvedValueOnce(undefined);

    render(<Register />);
    await fillValidForm(user);
    await user.click(getSubmitButton());

    await waitFor(() => {
      // Second argument is the interface language, third the Turnstile token; the
      // check is off in this suite (no VITE_TURNSTILE_SITE_KEY), so the widget never
      // mints one and register is called with null exactly as it was before the bot
      // check existed.
      expect(mockApiRegister).toHaveBeenCalledWith(
        {
          email: 'test@example.com',
          password: 'TestPass123!@#',
          first_name: 'John',
          last_name: 'Doe',
        },
        'en',
        null
      );
    });

    await waitFor(() => {
      expect(screen.getByText(/check your inbox/i)).toBeInTheDocument();
    });
    // The registered address is carried into the inbox message.
    expect(screen.getByText(/test@example\.com/)).toBeInTheDocument();

    expect(mockNavigate).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /create account/i })).not.toBeInTheDocument();
  });

  it('says a refusal in a toast when the answer comes after the page has gone', async () => {
    const user = userEvent.setup();
    const answer = deferred<void>();
    mockApiRegister.mockReturnValueOnce(answer.promise);
    const { unmount } = render(<Register />);
    await fillValidForm(user);
    await user.click(getSubmitButton());
    await waitFor(() => expect(mockApiRegister).toHaveBeenCalled());

    unmount();
    await act(async () => answer.reject(new HttpError('Refused', 409)));

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      description: 'Failed to create account',
      variant: 'destructive',
    });
  });

  describe('the answer to a refused registration', () => {
    const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';

    const sendRefused = async (error: unknown) => {
      const user = userEvent.setup();
      mockApiRegister.mockRejectedValueOnce(error);
      render(<Register />);
      await fillValidForm(user);
      await user.click(getSubmitButton());
      return user;
    };

    it.each([400, 409, 422])(
      'stands above the button for a %s until what was typed changes',
      async (status) => {
        const user = await sendRefused(new HttpError('Refused', status));

        expect(await screen.findByRole('alert')).toHaveTextContent('Failed to create account');
        expect(mockToast).not.toHaveBeenCalled();
        expect(screen.queryByText(/check your inbox/i)).not.toBeInTheDocument();
        expect(mockNavigate).not.toHaveBeenCalled();

        await user.type(getFirstNameInput(), 'x');

        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      }
    );

    it.each([
      [
        'a 429',
        new RateLimitError('Too many requests'),
        'Too many attempts. Please wait a moment and try again.',
      ],
      ['a 500', new ServerError(), UNAVAILABLE],
      ['a lost connection', new NetworkError(), UNAVAILABLE],
    ])('keeps the answer to %s until the next submit', async (_case, error, text) => {
      const user = await sendRefused(error);

      expect(await screen.findByRole('alert')).toHaveTextContent(text);
      await user.type(getFirstNameInput(), 'x');
      expect(screen.getByRole('alert')).toHaveTextContent(text);
      expect(mockToast).not.toHaveBeenCalled();

      mockApiRegister.mockImplementation(() => new Promise(() => {}));
      await user.click(getSubmitButton());

      await waitFor(() => expect(mockApiRegister).toHaveBeenCalledTimes(2));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  it('offers a resend control in the inbox state that resends with the submitted credentials', async () => {
    const user = userEvent.setup();
    mockApiRegister.mockResolvedValueOnce(undefined);
    mockResendVerification.mockResolvedValueOnce(undefined);

    render(<Register />);
    await fillValidForm(user);
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/check your inbox/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /resend/i }));

    await waitFor(() => {
      expect(mockResendVerification).toHaveBeenCalledWith(
        'test@example.com',
        'TestPass123!@#',
        'en'
      );
    });
  });

  // The confirmation email is written in the language the visitor is using, so the
  // page hands the API its interface language. i18n.language can carry a region
  // ("cs-CZ") or a language with no resources ("de-DE"); toSupportedLanguage clamps it.
  it.each([
    ['cs', 'cs'],
    ['cs-CZ', 'cs'],
    ['en', 'en'],
    ['de-DE', 'en'],
  ])('sends the language for interface language %s as %s', async (interfaceLanguage, expected) => {
    // GIVEN
    const user = userEvent.setup();
    mockApiRegister.mockResolvedValueOnce(undefined);
    render(<Register />);
    await fillValidForm(user);
    const submit = getSubmitButton();

    // WHEN: the visitor switches language after typing, as the switcher allows
    await act(async () => {
      await i18n.changeLanguage(interfaceLanguage);
    });
    try {
      await user.click(submit);

      // THEN
      await waitFor(() => {
        expect(mockApiRegister).toHaveBeenCalledWith(expect.anything(), expected, null);
      });
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('has link to login page', () => {
    render(<Register />);

    // Find sign-in links and verify at least one points to /login
    const loginLinks = screen.getAllByRole('link', { name: /sign in/i });
    const loginLink = loginLinks.find(
      (link) => link.getAttribute('href') === '/login'
    );
    expect(loginLink).toBeInTheDocument();
  });

  describe('the check-your-inbox screen', () => {
    const submitByKeyboard = async (user: ReturnType<typeof userEvent.setup>) => {
      mockApiRegister.mockResolvedValueOnce(undefined);
      render(<Register />);
      await fillValidForm(user);
      getSubmitButton().focus();
      await user.keyboard('{Enter}');
      return screen.findByRole('heading', { name: 'Check your inbox', level: 1 });
    };

    it('takes no focus when the page opens', () => {
      render(<Register />);

      expect(document.activeElement).toBe(document.body);
    });

    it('puts the focus on its heading and gives the page its title', async () => {
      const user = userEvent.setup();

      const heading = await submitByKeyboard(user);

      expect(document.activeElement).toBe(heading);
      expect(document.title).toBe('Check your inbox - BeCoMe');
    });

    it('moves no focus when the language changes', async () => {
      const user = userEvent.setup();
      const heading = await submitByKeyboard(user);
      await user.tab();
      const focused = document.activeElement;
      expect(focused).not.toBe(heading);
      expect(focused).not.toBe(document.body);

      try {
        await act(async () => {
          await i18n.changeLanguage('cs');
        });

        expect(heading).toHaveTextContent('Zkontrolujte schránku');
        expect(document.title).toBe('Zkontrolujte schránku - BeCoMe');
        expect(document.activeElement).toBe(focused);
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    });
  });

  describe('Turnstile bot check', () => {
    afterEach(() => {
      vi.unstubAllEnvs();
    });

    it('sends the minted token to register and resets the widget after a failed attempt', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockApiRegister.mockRejectedValueOnce(new Error('That domain cannot receive email'));
      const user = userEvent.setup();
      render(<Register />);
      await fillValidForm(user);

      await user.click(screen.getByRole('button', { name: /mint register token/i }));
      await user.click(getSubmitButton());

      await waitFor(() => {
        expect(mockApiRegister).toHaveBeenCalledWith(
          expect.objectContaining({ email: 'test@example.com' }),
          'en',
          'mock-turnstile-token'
        );
      });
      // The token is spent by the attempt that just failed; without a reset the
      // next click would send that same dead token and be refused again.
      await waitFor(() => {
        expect(mockTurnstileReset).toHaveBeenCalled();
      });
    });
  });
});
