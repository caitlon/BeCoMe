import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { deferred } from '@tests/support/deferred';
import { mockTurnstileReset } from '@tests/support/turnstile-field';
import i18n from '@/i18n';
import Login from '@/pages/Login';
import {
  ServerError,
  RateLimitError,
  ForbiddenError,
  UnauthorizedError,
  TURNSTILE_REFUSED_CODE,
} from '@/lib/errors';

// The two 403s POST /auth/login can answer, exactly as the API sends them. Only the
// code tells them apart: the detail is prose, and the status is the same.
const notVerified403 = () =>
  new ForbiddenError('Email address not verified. Check your inbox for the activation link.');
const turnstileRefused403 = () =>
  new ForbiddenError(
    'Could not confirm you are human. Reload the page and try again.',
    TURNSTILE_REFUSED_CODE
  );

// Mock useAuth
const mockLogin = vi.fn();
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    login: mockLogin,
    user: null,
    isLoading: false,
    isAuthenticated: false,
  }),
}));

vi.mock('@/components/forms', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/forms')>()),
  TurnstileField: (await import('@tests/support/turnstile-field')).TurnstileFieldStandIn,
}));

// The not-verified state's resend control calls api.resendVerification directly.
const mockResendVerification = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    resendVerification: (email: string, password: string, language: string) =>
      mockResendVerification(email, password, language),
  },
}));

// The page loads the projects page's module ahead. A stub, so that no test here evaluates that page.
vi.mock('@/pages/Projects', () => ({ default: () => null }));

// Mock useNavigate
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

describe('Login', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getEmailInput = () => screen.getByPlaceholderText('you@example.com');
  const getPasswordInput = () => screen.getByPlaceholderText('Enter your password');

  it('renders login form with email and password fields', () => {
    render(<Login />);

    expect(getEmailInput()).toBeInTheDocument();
    expect(getPasswordInput()).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /sign in/i })).toBeInTheDocument();
  });

  it('marks both fields as required', () => {
    render(<Login />);

    expect(getEmailInput()).toHaveAttribute('required');
    expect(getPasswordInput()).toHaveAttribute('required');
  });

  it('sets autocomplete attributes so password managers fill the right field', () => {
    render(<Login />);

    expect(getEmailInput()).toHaveAttribute('autocomplete', 'email');
    expect(getPasswordInput()).toHaveAttribute('autocomplete', 'current-password');
  });

  it('shows validation error for invalid email', async () => {
    const user = userEvent.setup();
    render(<Login />);

    const emailInput = getEmailInput();
    await user.type(emailInput, 'invalid-email');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/invalid.*email/i)).toBeInTheDocument();
    });
  });

  it('shows no email error when the empty field is left before any submit attempt', async () => {
    const user = userEvent.setup();
    render(<Login />);

    await user.click(getEmailInput());
    await user.tab();
    // Blurring the password field validates the whole form, so once its error shows
    // the email blur above has been validated too.
    await user.tab();
    await screen.findByText(/password.*required/i);

    expect(screen.queryByText(/invalid.*email/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/email.*required/i)).not.toBeInTheDocument();
    expect(getEmailInput()).not.toHaveAttribute('aria-invalid', 'true');
  });

  it('asks for the email when the form is submitted with it empty', async () => {
    const user = userEvent.setup();
    render(<Login />);

    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByText('Email is required')).toBeInTheDocument();
    expect(screen.queryByText(/invalid.*email/i)).not.toBeInTheDocument();
    expect(getEmailInput()).toHaveAttribute('aria-invalid', 'true');
    expect(mockLogin).not.toHaveBeenCalled();
  });

  it('updates the email error as the user types after a failed submit', async () => {
    const user = userEvent.setup();
    render(<Login />);

    await user.click(screen.getByRole('button', { name: /sign in/i }));
    await screen.findByText('Email is required');

    await user.type(getEmailInput(), 'a');

    expect(await screen.findByText('Invalid email address')).toBeInTheDocument();
    expect(screen.queryByText('Email is required')).not.toBeInTheDocument();
  });

  it('shows validation error for empty password', async () => {
    const user = userEvent.setup();
    render(<Login />);

    const passwordInput = getPasswordInput();
    await user.click(passwordInput);
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/password.*required/i)).toBeInTheDocument();
    });
  });

  it('shows loading state during submission', async () => {
    const user = userEvent.setup();
    mockLogin.mockImplementation(() => new Promise(() => {}));

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => {
      expect(screen.getByText(/signing in/i)).toBeInTheDocument();
    });
  });

  it('calls login on success and leaves the redirect to GuestRoute', async () => {
    const user = userEvent.setup();
    mockLogin.mockResolvedValueOnce(undefined);

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => {
      // Third argument is the Turnstile token; the check is off in this suite (no
      // VITE_TURNSTILE_SITE_KEY), so the widget never mints one and login is called
      // with null exactly as it was before the bot check existed.
      expect(mockLogin).toHaveBeenCalledWith('test@example.com', 'password123', null);
    });

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledExactlyOnceWith({
        title: 'Welcome back!',
        description: 'You have successfully signed in.',
      });
    });
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('shows the answer to a refused sign-in above the button, not in a toast', async () => {
    const user = userEvent.setup();
    mockLogin.mockRejectedValueOnce(new Error('Broken pipe'));

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'wrongpassword');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Broken pipe');
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('counts the two empty fields and starts at the first one', async () => {
    const user = userEvent.setup();
    render(<Login />);

    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(
      await screen.findByText("This form can't be sent yet. Check the 2 fields marked above.")
    ).toBeInTheDocument();
    expect(getEmailInput()).toHaveFocus();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  // Submitted through the form, not the button: the button ignores clicks while it is loading.
  it('sends one sign-in when the form is submitted twice in a row', async () => {
    const user = userEvent.setup();
    mockLogin.mockImplementation(() => new Promise(() => {}));

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');
    const form = screen.getByRole('button', { name: /sign in/i }).closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockLogin).toHaveBeenCalled());
    expect(mockLogin).toHaveBeenCalledOnce();
  });

  it('takes a second attempt after a failed one', async () => {
    const user = userEvent.setup();
    mockLogin.mockRejectedValueOnce('not an Error').mockResolvedValueOnce(undefined);

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid credentials');
    await user.click(await screen.findByRole('button', { name: /sign in/i }));

    await waitFor(() => expect(mockLogin).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    ['a ServerError', new ServerError(), 'The service is temporarily unavailable. Please try again in a moment.'],
    ['a RateLimitError', new RateLimitError(), 'Too many attempts. Please wait a moment and try again.'],
  ])('keeps the answer to %s while the person types', async (_case, error, text) => {
    const user = userEvent.setup();
    mockLogin.mockRejectedValueOnce(error);

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    await user.type(getPasswordInput(), 'x');
    expect(screen.getByRole('alert')).toHaveTextContent(text);
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('says the refusal in the other language once the page is switched to it', async () => {
    const user = userEvent.setup();
    mockLogin.mockRejectedValueOnce(new ServerError());

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');
    await user.click(screen.getByRole('button', { name: /sign in/i }));
    await screen.findByRole('alert');

    try {
      await act(async () => {
        await i18n.changeLanguage('cs');
      });

      expect(screen.getByRole('alert')).toHaveTextContent(
        'Služba je dočasně nedostupná. Zkuste to prosím za chvíli.'
      );
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('has link to registration page', () => {
    render(<Login />);

    const registerLink = screen.getByRole('link', { name: /create one/i });
    expect(registerLink).toHaveAttribute('href', '/register');
  });


  it('marks submit aria-disabled while loading', async () => {
    const user = userEvent.setup();
    mockLogin.mockImplementation(() => new Promise(() => {}));

    render(<Login />);

    await user.type(getEmailInput(), 'test@example.com');
    await user.type(getPasswordInput(), 'password123');

    const submitButton = screen.getByRole('button', { name: /sign in/i });
    await user.click(submitButton);

    await waitFor(() => {
      const loadingButton = screen.getByRole('button', { name: /signing in/i });
      expect(loadingButton).toHaveAttribute('aria-disabled', 'true');
    });
  });

  describe('unverified account (403, no code)', () => {
    beforeEach(() => {
      mockResendVerification.mockReset();
    });

    it('shows a not-verified state with a resend control instead of the generic refusal', async () => {
      const user = userEvent.setup();
      mockLogin.mockRejectedValueOnce(notVerified403());

      render(<Login />);

      await user.type(getEmailInput(), 'unverified@example.com');
      await user.type(getPasswordInput(), 'CorrectHorse123!');
      await user.click(screen.getByRole('button', { name: /sign in/i }));

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /resend/i })).toBeInTheDocument();
      });

      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(mockToast).not.toHaveBeenCalled();
      expect(mockNavigate).not.toHaveBeenCalled();
    });

    it('names a wrong email or password in our words, with no resend control', async () => {
      const user = userEvent.setup();
      mockLogin.mockRejectedValueOnce(
        new UnauthorizedError('Server wording of a refused sign-in', 'invalid_credentials')
      );

      render(<Login />);

      await user.type(getEmailInput(), 'test@example.com');
      await user.type(getPasswordInput(), 'wrongpassword');
      await user.click(screen.getByRole('button', { name: /sign in/i }));

      expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect email or password.');
      expect(screen.queryByRole('button', { name: /resend/i })).not.toBeInTheDocument();

      // The answer is about what was typed, so it goes with the next change of it.
      await user.type(getPasswordInput(), 'x');
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('says it in a toast when the answer comes after the page has gone', async () => {
      const user = userEvent.setup();
      const answer = deferred<void>();
      mockLogin.mockReturnValueOnce(answer.promise);
      const { unmount } = render(<Login />);
      await user.type(getEmailInput(), 'unverified@example.com');
      await user.type(getPasswordInput(), 'CorrectHorse123!');
      await user.click(screen.getByRole('button', { name: /sign in/i }));
      await waitFor(() => expect(mockLogin).toHaveBeenCalled());

      unmount();
      await act(async () => answer.reject(notVerified403()));

      expect(mockToast).toHaveBeenCalledExactlyOnceWith({
        description: 'Confirm your email to continue',
        variant: 'destructive',
      });
    });

    it('resends the verification email using the address and password typed into the form', async () => {
      const user = userEvent.setup();
      mockLogin.mockRejectedValueOnce(notVerified403());
      mockResendVerification.mockResolvedValueOnce(undefined);

      render(<Login />);

      await user.type(getEmailInput(), 'unverified@example.com');
      await user.type(getPasswordInput(), 'CorrectHorse123!');
      await user.click(screen.getByRole('button', { name: /sign in/i }));

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /resend/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /resend/i }));

      await waitFor(() => {
        expect(mockResendVerification).toHaveBeenCalledWith(
          'unverified@example.com',
          'CorrectHorse123!',
          'en'
        );
      });
    });

    it('lets the user return to the login form from the not-verified state', async () => {
      const user = userEvent.setup();
      mockLogin.mockRejectedValueOnce(notVerified403());

      render(<Login />);

      await user.type(getEmailInput(), 'unverified@example.com');
      await user.type(getPasswordInput(), 'CorrectHorse123!');
      await user.click(screen.getByRole('button', { name: /sign in/i }));

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /resend/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /try signing in again/i }));

      expect(getEmailInput()).toBeInTheDocument();
      expect(getEmailInput()).toHaveValue('unverified@example.com');
      expect(screen.queryByRole('button', { name: /resend/i })).not.toBeInTheDocument();
    });
  });

  describe('the screen of an unconfirmed address', () => {
    const submitByKeyboard = async (user: ReturnType<typeof userEvent.setup>) => {
      mockLogin.mockRejectedValueOnce(notVerified403());
      render(<Login />);
      await user.type(getEmailInput(), 'unverified@example.com');
      await user.type(getPasswordInput(), 'CorrectHorse123!');
      screen.getByRole('button', { name: /sign in/i }).focus();
      await user.keyboard('{Enter}');
      return screen.findByRole('heading', {
        name: 'Confirm your email to continue',
        level: 1,
      });
    };

    it('takes no focus when the page opens', () => {
      render(<Login />);

      expect(document.activeElement).toBe(document.body);
    });

    it('puts the focus on its heading and gives the page its title', async () => {
      const user = userEvent.setup();

      const heading = await submitByKeyboard(user);

      expect(document.activeElement).toBe(heading);
      expect(document.title).toBe('Confirm your email to continue - BeCoMe');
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

        expect(heading).toHaveTextContent('Pro pokračování potvrďte e-mail');
        expect(document.title).toBe('Pro pokračování potvrďte e-mail - BeCoMe');
        expect(document.activeElement).toBe(focused);
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    });

    it('puts the focus on the heading of the form it goes back to', async () => {
      const user = userEvent.setup();
      await submitByKeyboard(user);

      screen.getByRole('button', { name: /try signing in again/i }).focus();
      await user.keyboard('{Enter}');

      expect(document.activeElement).toBe(
        screen.getByRole('heading', { name: 'Welcome Back', level: 1 })
      );
      expect(document.title).toBe('Sign In - BeCoMe');
    });
  });

  describe('the projects page, loaded ahead', () => {
    // A fresh registry, so that each test sees an import of its own.
    beforeEach(() => {
      vi.resetModules();
    });

    // The tests below register a module of their own, which would stay for the rest of the file.
    afterEach(() => {
      vi.doMock('@/pages/Projects', () => ({ default: () => null }));
    });

    it('imports it when the form opens', async () => {
      const imported = vi.fn(() => ({ default: () => null }));
      vi.doMock('@/pages/Projects', imported);

      render(<Login />);
      await vi.dynamicImportSettled();

      expect(imported).toHaveBeenCalledOnce();
    });

    it('shows nothing and keeps the form usable when the import fails', async () => {
      const importFails = vi.fn(() => {
        throw new Error('chunk gone');
      });
      vi.doMock('@/pages/Projects', importFails);
      const user = userEvent.setup();

      render(<Login />);
      await vi.dynamicImportSettled();

      expect(importFails).toHaveBeenCalled();
      expect(mockToast).not.toHaveBeenCalled();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();

      await user.type(getEmailInput(), 'test@example.com');
      await user.type(getPasswordInput(), 'password123');
      await user.click(screen.getByRole('button', { name: /sign in/i }));

      await waitFor(() => {
        expect(mockLogin).toHaveBeenCalledWith('test@example.com', 'password123', null);
      });
    });
  });

  describe('Turnstile bot check', () => {
    afterEach(() => {
      vi.unstubAllEnvs();
    });

    it('does not read a refused bot check as an unverified account', async () => {
      // The defect this guards: both refusals are 403 on this route, and claiming
      // every 403 as the unverified case meant that during a siteverify outage -
      // the check is fail-closed, so every sign-in is refused - each user was told
      // their long-verified account was unconfirmed, and pointed at a resend flow
      // guarded by the same check.
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockLogin.mockRejectedValueOnce(turnstileRefused403());
      const user = userEvent.setup();
      render(<Login />);

      await user.type(getEmailInput(), 'verified@example.com');
      await user.type(getPasswordInput(), 'CorrectHorse123!');
      await user.click(screen.getByRole('button', { name: /mint login token/i }));

      const submitButton = screen.getByRole('button', { name: /sign in/i });
      await waitFor(() => expect(submitButton).not.toBeDisabled());
      await user.click(submitButton);

      expect(await screen.findByRole('alert')).toHaveTextContent(
        "We couldn't confirm you are human. Please try again."
      );

      expect(screen.queryByRole('button', { name: /resend/i })).not.toBeInTheDocument();
      expect(screen.queryByText(/hasn't confirmed its email address/i)).not.toBeInTheDocument();
      expect(getEmailInput()).toHaveValue('verified@example.com');
      // The refused token is spent, so the retry the message invites needs a new one.
      expect(mockTurnstileReset).toHaveBeenCalled();
    });

    it('sends the minted token to login and resets the widget after a failed attempt', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockLogin.mockRejectedValueOnce(new Error('Invalid credentials'));
      const user = userEvent.setup();
      render(<Login />);

      await user.type(getEmailInput(), 'test@example.com');
      await user.type(getPasswordInput(), 'password123');
      await user.click(screen.getByRole('button', { name: /mint login token/i }));

      const submitButton = screen.getByRole('button', { name: /sign in/i });
      await waitFor(() => expect(submitButton).not.toBeDisabled());
      await user.click(submitButton);

      await waitFor(() => {
        expect(mockLogin).toHaveBeenCalledWith(
          'test@example.com',
          'password123',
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
