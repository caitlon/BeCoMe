import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { deferred } from '@tests/support/deferred';
import { listenToTheFocus } from '@tests/support/focus';
import { mockTurnstileReset } from '@tests/support/turnstile-field';
import i18n from '@/i18n';
import ForgotPassword from '@/pages/ForgotPassword';
import {
  ForbiddenError,
  HttpError,
  NetworkError,
  RateLimitError,
  ServerError,
  TURNSTILE_REFUSED_CODE,
} from '@/lib/errors';

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

// Mock the API client (the page calls api.forgotPassword directly)
const mockForgotPassword = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    forgotPassword: (email: string, language: string, turnstileToken?: string | null) =>
      mockForgotPassword(email, language, turnstileToken),
  },
}));

vi.mock('@/components/forms', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/forms')>()),
  TurnstileField: (await import('@tests/support/turnstile-field')).TurnstileFieldStandIn,
}));

describe('ForgotPassword', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getEmailInput = () => screen.getByPlaceholderText('you@example.com');
  const getSubmitButton = () => screen.getByRole('button', { name: /send reset link/i });

  it('renders the email field and submit button', () => {
    render(<ForgotPassword />);

    expect(getEmailInput()).toBeInTheDocument();
    expect(getSubmitButton()).toBeInTheDocument();
  });

  it('sets autocomplete="email" so password managers fill the right field', () => {
    render(<ForgotPassword />);

    expect(getEmailInput()).toHaveAttribute('autocomplete', 'email');
  });

  it('shows no email error when the empty field is left before any submit attempt', async () => {
    const user = userEvent.setup();
    render(<ForgotPassword />);

    await user.click(getEmailInput());
    await user.tab();
    await act(async () => {});

    expect(screen.queryByText(/invalid.*email/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/email.*required/i)).not.toBeInTheDocument();
    expect(getEmailInput()).not.toHaveAttribute('aria-invalid', 'true');
  });

  it('asks for the email when the form is submitted with it empty', async () => {
    const user = userEvent.setup();
    render(<ForgotPassword />);
    const heard = listenToTheFocus();

    await user.click(getSubmitButton());

    expect(await screen.findByText('Email is required')).toBeInTheDocument();
    expect(
      screen.getByText("This form can't be sent yet. Check the field marked above.")
    ).toBeInTheDocument();
    expect(getEmailInput()).toHaveFocus();
    expect(heard[heard.length - 1]).toBe('Email is required');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(/invalid.*email/i)).not.toBeInTheDocument();
    expect(getEmailInput()).toHaveAttribute('aria-invalid', 'true');
    expect(mockForgotPassword).not.toHaveBeenCalled();
  });

  it('marks the address as required, with no star to explain', () => {
    render(<ForgotPassword />);

    expect(getEmailInput()).toHaveAttribute('required');
    expect(screen.queryByText(/fields marked/i)).not.toBeInTheDocument();
  });

  // Submitted through the form, not the button: the button ignores clicks while it is loading.
  it('sends one request when the form is submitted twice in a row', async () => {
    const user = userEvent.setup();
    mockForgotPassword.mockImplementation(() => new Promise(() => {}));
    render(<ForgotPassword />);
    await user.type(getEmailInput(), 'user@example.com');

    const form = getSubmitButton().closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockForgotPassword).toHaveBeenCalled());
    expect(mockForgotPassword).toHaveBeenCalledOnce();
  });

  it('shows a validation error for an invalid email', async () => {
    const user = userEvent.setup();
    render(<ForgotPassword />);

    await user.type(getEmailInput(), 'not-an-email');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/invalid.*email/i)).toBeInTheDocument();
    });
  });

  it('calls api.forgotPassword and shows a generic success message', async () => {
    const user = userEvent.setup();
    mockForgotPassword.mockResolvedValueOnce(undefined);
    render(<ForgotPassword />);

    await user.type(getEmailInput(), 'user@example.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      // Second argument is the interface language, third the Turnstile token; the
      // check is off in this suite (no VITE_TURNSTILE_SITE_KEY), so the widget never
      // mints one and forgotPassword is called with null exactly as it was before the
      // bot check existed.
      expect(mockForgotPassword).toHaveBeenCalledWith('user@example.com', 'en', null);
    });
    await waitFor(() => {
      expect(screen.getByText(/if that email is registered/i)).toBeInTheDocument();
    });
  });

  // The reset email is written in the language the visitor is using, so the page
  // hands the API its interface language, the way the registration page does.
  it.each([
    ['en', 'en'],
    ['cs', 'cs'],
  ])('sends the language for interface language %s as %s', async (interfaceLanguage, expected) => {
    const user = userEvent.setup();
    mockForgotPassword.mockResolvedValueOnce(undefined);
    render(<ForgotPassword />);
    await user.type(getEmailInput(), 'user@example.com');
    const submit = getSubmitButton();

    // The visitor switches language after typing, as the switcher allows.
    await act(async () => {
      await i18n.changeLanguage(interfaceLanguage);
    });
    try {
      await user.click(submit);

      await waitFor(() => {
        expect(mockForgotPassword).toHaveBeenCalledWith('user@example.com', expected, null);
      });
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('shows the same success message even when the request fails (anti-enumeration)', async () => {
    const user = userEvent.setup();
    mockForgotPassword.mockRejectedValueOnce(new Error('boom'));
    render(<ForgotPassword />);

    await user.type(getEmailInput(), 'user@example.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/if that email is registered/i)).toBeInTheDocument();
    });
  });

  // Only what is decided before the address is read may surface (the bot check and
  // the per-IP limiter). A server fault can be specific to a registered address, so
  // a 5xx or a dropped connection must look the same as success.
  it.each([
    ['a 400', new HttpError('Refused', 400)],
    ['a 409', new HttpError('Refused', 409)],
    ['a 422', new HttpError('Refused', 422)],
    ['a 500', new ServerError()],
    ['a network failure', new NetworkError()],
  ])('still shows the confirmation panel on %s (anti-enumeration)', async (_label, error) => {
    const user = userEvent.setup();
    mockForgotPassword.mockRejectedValueOnce(error);
    render(<ForgotPassword />);

    await user.type(getEmailInput(), 'user@example.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/if that email is registered/i)).toBeInTheDocument();
    });
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('does not claim a link was sent when the request was rate limited', async () => {
    const user = userEvent.setup();
    mockForgotPassword.mockRejectedValueOnce(new RateLimitError('Too many requests', 45));
    render(<ForgotPassword />);

    await user.type(getEmailInput(), 'user@example.com');
    await user.click(getSubmitButton());

    const text = 'Too many attempts. Please try again in 45s.';
    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    expect(mockToast).not.toHaveBeenCalled();
    await user.type(getEmailInput(), 'x');
    expect(screen.getByRole('alert')).toHaveTextContent(text);
    expect(screen.queryByText(/if that email is registered/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/reset link is on its way/i)).not.toBeInTheDocument();
    expect(getEmailInput()).toBeInTheDocument();
    expect(getSubmitButton()).toBeInTheDocument();
  });

  describe('an answer that comes after the page has gone', () => {
    const sendAndLeave = async () => {
      const user = userEvent.setup();
      const answer = deferred<void>();
      mockForgotPassword.mockReturnValueOnce(answer.promise);
      const { unmount } = render(<ForgotPassword />);
      await user.type(getEmailInput(), 'user@example.com');
      await user.click(getSubmitButton());
      await waitFor(() => expect(mockForgotPassword).toHaveBeenCalled());
      unmount();
      return answer;
    };

    it('says a limit in a toast', async () => {
      const answer = await sendAndLeave();

      await act(async () => answer.reject(new RateLimitError('Too many requests', 45)));

      expect(mockToast).toHaveBeenCalledExactlyOnceWith({
        description: 'Too many attempts. Please try again in 45s.',
        variant: 'destructive',
      });
    });

    // A failure can be specific to a registered address, so it must not be told apart from
    // a success even here.
    it.each([
      ['a success', undefined],
      ['a 400', new HttpError('Refused', 400)],
      ['a 500', new ServerError()],
      ['a lost connection', new NetworkError()],
    ])('says nothing of %s', async (_case, error) => {
      const answer = await sendAndLeave();

      await act(async () => (error ? answer.reject(error) : answer.resolve()));

      expect(mockToast).not.toHaveBeenCalled();
    });
  });

  it('shows a loading state during submission', async () => {
    const user = userEvent.setup();
    mockForgotPassword.mockImplementation(() => new Promise(() => {}));
    render(<ForgotPassword />);

    await user.type(getEmailInput(), 'user@example.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText(/sending/i)).toBeInTheDocument();
    });
  });

  it('has a link back to login', () => {
    render(<ForgotPassword />);

    const loginLink = screen.getByRole('link', { name: /back to sign in/i });
    expect(loginLink).toHaveAttribute('href', '/login');
  });

  describe('the confirmation screen', () => {
    const submitByKeyboard = async (user: ReturnType<typeof userEvent.setup>) => {
      mockForgotPassword.mockResolvedValueOnce(undefined);
      render(<ForgotPassword />);
      await user.type(getEmailInput(), 'user@example.com');
      getSubmitButton().focus();
      await user.keyboard('{Enter}');
      return screen.findByRole('heading', { name: 'Check your inbox', level: 1 });
    };

    it('takes no focus when the page opens', () => {
      render(<ForgotPassword />);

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
      await submitByKeyboard(user);
      await user.tab();
      const link = screen.getByRole('link', { name: 'Back to sign in' });
      expect(document.activeElement).toBe(link);

      try {
        await act(async () => {
          await i18n.changeLanguage('cs');
        });

        expect(document.title).toBe('Zkontrolujte schránku - BeCoMe');
        expect(document.activeElement).toBe(link);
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

    it('sends the minted token and leaves no widget behind when the attempt fails', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockForgotPassword.mockRejectedValueOnce(new Error('boom'));
      const user = userEvent.setup();
      render(<ForgotPassword />);

      await user.type(getEmailInput(), 'user@example.com');
      await user.click(screen.getByRole('button', { name: /mint password_reset token/i }));
      await user.click(getSubmitButton());

      await waitFor(() => {
        expect(mockForgotPassword).toHaveBeenCalledWith(
          'user@example.com',
          'en',
          'mock-turnstile-token'
        );
      });

      // An ordinary failure is swallowed to keep the answer identical for a
      // registered and an unregistered address, so the confirmation panel replaces
      // the form and takes the widget with it. There is nothing left to hand a fresh
      // token to. A refused bot check is the one exception — see the test below.
      await waitFor(() => {
        expect(screen.getByText(/reset link is on its way/i)).toBeInTheDocument();
      });
      expect(
        screen.queryByRole('button', { name: /mint password_reset token/i })
      ).not.toBeInTheDocument();
    });

    it('does not claim a link was sent when the bot check refused the request', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockForgotPassword.mockRejectedValueOnce(
        new ForbiddenError('Bot check failed.', TURNSTILE_REFUSED_CODE)
      );
      const user = userEvent.setup();
      render(<ForgotPassword />);

      await user.type(getEmailInput(), 'user@example.com');
      await user.click(screen.getByRole('button', { name: /mint password_reset token/i }));
      await user.click(getSubmitButton());

      await waitFor(() => expect(mockForgotPassword).toHaveBeenCalled());
      await waitFor(() => expect(mockTurnstileReset).toHaveBeenCalled());
      expect(screen.getByRole('alert')).toHaveTextContent(
        "We couldn't confirm you are human. Please try again."
      );

      // Nothing was sent, so the confirmation panel would be a lie — and it would
      // unmount the widget, leaving the user with no way to earn a fresh challenge.
      // The form stays put with the widget on it.
      expect(screen.queryByText(/reset link is on its way/i)).not.toBeInTheDocument();
      expect(
        screen.getByRole('button', { name: /mint password_reset token/i })
      ).toBeInTheDocument();
    });

    it('keeps the widget and the form when the request was rate limited', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockForgotPassword.mockRejectedValueOnce(new RateLimitError('Too many requests'));
      const user = userEvent.setup();
      render(<ForgotPassword />);

      await user.type(getEmailInput(), 'user@example.com');
      await user.click(screen.getByRole('button', { name: /mint password_reset token/i }));
      await user.click(getSubmitButton());

      await waitFor(() => expect(mockForgotPassword).toHaveBeenCalled());

      // The bot check runs before the limiter, so its token is already spent: the
      // widget is reset to mint a fresh one.
      await waitFor(() => expect(mockTurnstileReset).toHaveBeenCalled());
      expect(screen.queryByText(/reset link is on its way/i)).not.toBeInTheDocument();
      expect(
        screen.getByRole('button', { name: /mint password_reset token/i })
      ).toBeInTheDocument();
    });
  });

  describe('without a network', () => {
    afterEach(() => {
      vi.restoreAllMocks();
      vi.unstubAllEnvs();
    });

    const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';

    // The bot check is on and no token is minted, so a form that asked for one would still wait.
    it('says that the service is unavailable, keeps the form and sends nothing', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
      const user = userEvent.setup();
      render(<ForgotPassword />);
      await user.type(getEmailInput(), 'user@example.com');

      await user.click(getSubmitButton());

      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent(UNAVAILABLE);
      expect(mockForgotPassword).not.toHaveBeenCalled();
      expect(mockTurnstileReset).not.toHaveBeenCalled();
      expect(screen.queryByText(/reset link is on its way/i)).not.toBeInTheDocument();
      await user.type(getEmailInput(), 'x');
      expect(alert).toBeInTheDocument();
    });

    it('sends the address once the network is back', async () => {
      const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
      mockForgotPassword.mockResolvedValueOnce(undefined);
      const user = userEvent.setup();
      render(<ForgotPassword />);
      await user.type(getEmailInput(), 'user@example.com');
      await user.click(getSubmitButton());
      await screen.findByRole('alert');

      onLine.mockReturnValue(true);
      await user.click(getSubmitButton());

      expect(await screen.findByText(/reset link is on its way/i)).toBeInTheDocument();
      expect(mockForgotPassword).toHaveBeenCalledOnce();
    });
  });
});
