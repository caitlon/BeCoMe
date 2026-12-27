import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { mockTurnstileReset } from '@tests/support/turnstile-field';
import i18n from '@/i18n';
import { ResendVerification } from '@/components/auth/ResendVerification';
import { ForbiddenError, NetworkError, RateLimitError, ServerError } from '@/lib/errors';

const mockResendVerification = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    resendVerification: (
      email: string,
      password: string,
      language: string,
      turnstileToken?: string | null
    ) => mockResendVerification(email, password, language, turnstileToken),
  },
}));

vi.mock('@/components/forms', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/forms')>()),
  TurnstileField: (await import('@tests/support/turnstile-field')).TurnstileFieldStandIn,
}));

describe('ResendVerification', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // Anchored so it never collides with the Turnstile "mint resend_verification
  // token" button the mock below renders alongside it (that name also contains
  // "resend", since it echoes the action prop verbatim).
  const getButton = () =>
    screen.getByRole('button', { name: /^resend confirmation/i });

  it('renders a button to resend the verification email', () => {
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    expect(getButton()).toBeInTheDocument();
  });

  it('calls api.resendVerification with the email and password on click', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockResolvedValueOnce(undefined);
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());

    await waitFor(() => {
      // Third argument is the interface language, fourth the Turnstile token; the
      // check is off in this suite (no VITE_TURNSTILE_SITE_KEY), so the widget never
      // mints one and resendVerification is called with null exactly as it was before
      // the bot check existed.
      expect(mockResendVerification).toHaveBeenCalledWith(
        'user@example.com',
        'CorrectHorse123!',
        'en',
        null
      );
    });
  });

  // The new link is written in the language the visitor is using. i18n.language can
  // carry a region ("cs-CZ") or a language with no resources ("de-DE"), so the
  // component clamps it before it reaches the API.
  it.each([
    ['cs', 'cs'],
    ['cs-CZ', 'cs'],
    ['en', 'en'],
    ['de-DE', 'en'],
  ])('sends the language for interface language %s as %s', async (interfaceLanguage, expected) => {
    // GIVEN
    const user = userEvent.setup();
    mockResendVerification.mockResolvedValueOnce(undefined);
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);
    const button = getButton();

    // WHEN
    await act(async () => {
      await i18n.changeLanguage(interfaceLanguage);
    });
    try {
      await user.click(button);

      // THEN
      await waitFor(() => {
        expect(mockResendVerification).toHaveBeenCalledWith(
          'user@example.com',
          'CorrectHorse123!',
          expected,
          null
        );
      });
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('shows a loading state while the request is in flight', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockImplementation(() => new Promise(() => {}));
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());

    await waitFor(() => {
      expect(screen.getByText(/sending/i)).toBeInTheDocument();
    });
  });

  it('shows a success message once the resend request resolves', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockResolvedValueOnce(undefined);
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/on its way/i);
    });
  });

  it('shows an error message with its icon when the resend request fails', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockRejectedValueOnce(new Error('boom'));
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());

    const alert = await screen.findByRole('alert');
    expect(alert.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  it.each([
    ['with a delay', new RateLimitError('Too many requests', 30), 'Too many attempts. Please try again in 30s.'],
    ['without one', new RateLimitError(), 'Too many attempts. Please wait a moment and try again.'],
  ])('says how long to wait after a limit %s', async (_case, error, text) => {
    const user = userEvent.setup();
    mockResendVerification.mockRejectedValueOnce(error);
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());

    expect(await screen.findByRole('alert')).toHaveTextContent(text);
  });

  it.each([
    ['a network failure', new NetworkError()],
    ['a 500', new ServerError()],
  ])('says only that the send failed after %s', async (_case, error) => {
    const user = userEvent.setup();
    mockResendVerification.mockRejectedValueOnce(error);
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Something went wrong. Please try again in a moment.'
    );
  });

  it('says the wait in the other language once the page is switched to it', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockRejectedValueOnce(new RateLimitError('Too many requests', 30));
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);
    await user.click(getButton());
    await screen.findByRole('alert');

    try {
      await act(async () => {
        await i18n.changeLanguage('cs');
      });

      expect(screen.getByRole('alert')).toHaveTextContent(
        'Příliš mnoho pokusů. Zkuste to znovu za 30 s.'
      );
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('says that the bot check refused the send, in either language', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockRejectedValueOnce(
      new ForbiddenError('English server detail', 'turnstile_refused')
    );
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);
    await user.click(getButton());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "We couldn't confirm you are human. Please try again."
    );
    try {
      await act(async () => {
        await i18n.changeLanguage('cs');
      });

      expect(screen.getByRole('alert')).toHaveTextContent(
        'Nepodařilo se ověřit, že nejste robot. Zkuste to prosím znovu.'
      );
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('allows retrying after a failure', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockRejectedValueOnce(new Error('boom'));
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());
    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });

    mockResendVerification.mockResolvedValueOnce(undefined);
    await user.click(getButton());

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/on its way/i);
    });
    expect(mockResendVerification).toHaveBeenCalledTimes(2);
  });

  it('is not disabled after a successful send, so the user can request another one', async () => {
    const user = userEvent.setup();
    mockResendVerification.mockResolvedValueOnce(undefined);
    render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

    await user.click(getButton());
    await waitFor(() => {
      expect(screen.getByRole('status')).toBeInTheDocument();
    });

    expect(getButton()).not.toBeDisabled();
  });

  describe('Turnstile bot check', () => {
    afterEach(() => {
      vi.unstubAllEnvs();
    });

    it('sends the minted token to resendVerification and resets the widget after a failed attempt', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockResendVerification.mockRejectedValueOnce(new Error('boom'));
      const user = userEvent.setup();
      render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

      await user.click(screen.getByRole('button', { name: /mint resend_verification token/i }));
      await waitFor(() => expect(getButton()).not.toBeDisabled());
      await user.click(getButton());

      await waitFor(() => {
        expect(mockResendVerification).toHaveBeenCalledWith(
          'user@example.com',
          'CorrectHorse123!',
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

    it('resets the widget after a successful send, so a second one cannot replay the token', async () => {
      vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
      mockResendVerification.mockResolvedValueOnce(undefined);
      const user = userEvent.setup();
      render(<ResendVerification email="user@example.com" password="CorrectHorse123!" />);

      await user.click(screen.getByRole('button', { name: /mint resend_verification token/i }));
      await waitFor(() => expect(getButton()).not.toBeDisabled());
      await user.click(getButton());

      await waitFor(() => {
        expect(screen.getByRole('status')).toBeInTheDocument();
      });
      // A success spends the token exactly as a failure does, and this control is the
      // one that stays on screen afterwards by design (the test above asserts it is
      // still enabled). Without a reset here, asking for a second link replays the
      // token the first one already redeemed and is refused for a reason the user
      // can do nothing about.
      await waitFor(() => {
        expect(mockTurnstileReset).toHaveBeenCalled();
      });
    });
  });
});
