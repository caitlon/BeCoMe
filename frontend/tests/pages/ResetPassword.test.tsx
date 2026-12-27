import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { deferred } from '@tests/support/deferred';
import { listenToTheFocus } from '@tests/support/focus';
import ResetPassword from '@/pages/ResetPassword';
import { HttpError, NetworkError, RateLimitError, ServerError } from '@/lib/errors';

// Mock the API client (the page calls api.resetPassword directly)
const mockResetPassword = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    resetPassword: (token: string, password: string) => mockResetPassword(token, password),
  },
}));

// Mock navigation and the reset token read from the URL query string
const mockNavigate = vi.fn();
const routeState: { token: string | null } = { token: 'valid-reset-token' };
vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
    useSearchParams: () => [{ get: () => routeState.token }, vi.fn()],
  };
});

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

// The page checks the session again after a reset.
const mockRefreshUser = vi.fn();
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    login: vi.fn(),
    logout: vi.fn(),
    refreshUser: () => mockRefreshUser(),
  }),
}));

describe('ResetPassword', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    routeState.token = 'valid-reset-token';
  });

  const getPasswordInput = () => screen.getByPlaceholderText('Min. 12 characters');
  const getConfirmInput = () => screen.getByPlaceholderText('Confirm your password');
  const getSubmitButton = () => screen.getByRole('button', { name: /reset password/i });

  it('renders the password and confirm fields when a token is present', () => {
    render(<ResetPassword />);

    expect(getPasswordInput()).toBeInTheDocument();
    expect(getConfirmInput()).toBeInTheDocument();
    expect(getSubmitButton()).toBeInTheDocument();
  });

  it('shows an invalid-link message when the token is missing', () => {
    routeState.token = null;
    render(<ResetPassword />);

    expect(screen.getByText(/this reset link is invalid/i)).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /request a new link/i });
    expect(link).toHaveAttribute('href', '/forgot-password');
  });

  it('sets autocomplete="new-password" on both password fields', () => {
    render(<ResetPassword />);

    expect(getPasswordInput()).toHaveAttribute('autocomplete', 'new-password');
    expect(getConfirmInput()).toHaveAttribute('autocomplete', 'new-password');
  });

  it('shows the password requirements checklist when typing', async () => {
    const user = userEvent.setup();
    render(<ResetPassword />);

    await user.type(getPasswordInput(), 'test');

    await waitFor(() => {
      expect(screen.getByText(/at least 12 characters/i)).toBeInTheDocument();
      expect(screen.getByText(/an uppercase letter/i)).toBeInTheDocument();
    });
  });

  it('ties the password requirements to the password field and says which are met', async () => {
    const user = userEvent.setup();
    render(<ResetPassword />);

    const input = getPasswordInput();
    expect(input).not.toHaveAttribute('aria-describedby');

    await user.type(input, 'Password');

    expect(getConfirmInput()).toHaveAttribute('aria-invalid', 'false');
    const checklist = document.getElementById(input.getAttribute('aria-describedby') ?? '');
    expect(checklist).toHaveTextContent('At least 12 characters not met');
    expect(checklist).toHaveTextContent('An uppercase letter (A-Z) met');

    await user.clear(input);
    await user.type(input, 'TestPass123!@#');

    expect(input).not.toHaveAttribute('aria-describedby');
  });

  it('shows an error when passwords do not match', async () => {
    const user = userEvent.setup();
    render(<ResetPassword />);

    await user.type(getPasswordInput(), 'TestPass123!@#');
    await user.type(getConfirmInput(), 'Different123!@#');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/passwords must match/i)).toBeInTheDocument();
    });
  });

  it('judges the confirmation anew when the first password is repaired', async () => {
    const user = userEvent.setup();
    render(<ResetPassword />);
    await user.type(getPasswordInput(), 'BrandNewPass456!x');
    await user.type(getConfirmInput(), 'BrandNewPass456!');
    await user.type(getPasswordInput(), '{Backspace}');
    await waitFor(() => expect(getConfirmInput()).toHaveAttribute('aria-invalid', 'false'));
    await user.type(getPasswordInput(), 'x');
    await user.click(getSubmitButton());
    const mismatch = await screen.findByText('Passwords must match');
    await user.type(getPasswordInput(), 'y');
    expect(screen.getByText('Passwords must match')).toBe(mismatch);
    await user.type(getPasswordInput(), '{Backspace}{Backspace}');
    await waitFor(() => expect(mismatch).not.toBeInTheDocument());
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
  });

  it('marks both fields as required, with no star to explain', () => {
    render(<ResetPassword />);

    expect(getPasswordInput()).toHaveAttribute('required');
    expect(getConfirmInput()).toHaveAttribute('required');
    expect(screen.queryByText(/fields marked/i)).not.toBeInTheDocument();
  });

  it('shows what is missing on an empty press, and judges a confirmation filled first', async () => {
    const user = userEvent.setup();
    render(<ResetPassword />);
    const heard = listenToTheFocus();

    await user.click(getSubmitButton());

    expect(
      await screen.findByText("This form can't be sent yet. Check the 2 fields marked above.")
    ).toBeInTheDocument();
    expect(getPasswordInput()).toHaveFocus();
    expect(heard[heard.length - 1]).toBe('At least 12 characters');
    expect(screen.getByText('Password is required')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockResetPassword).not.toHaveBeenCalled();
    // As a password manager fills it: the field never has the focus.
    fireEvent.change(getConfirmInput(), { target: { value: 'BrandNewPass456!' } });
    await user.type(getPasswordInput(), 'BrandNewPass456!');
    await waitFor(() => expect(screen.queryByText(/can't be sent/)).not.toBeInTheDocument());
  });

  // Submitted through the form, not the button: the button ignores clicks while it is loading.
  it('sends one reset when the form is submitted twice in a row', async () => {
    const user = userEvent.setup();
    mockResetPassword.mockImplementation(() => new Promise(() => {}));
    render(<ResetPassword />);
    await user.type(getPasswordInput(), 'BrandNewPass456!');
    await user.type(getConfirmInput(), 'BrandNewPass456!');

    const form = getSubmitButton().closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockResetPassword).toHaveBeenCalled());
    expect(mockResetPassword).toHaveBeenCalledOnce();
  });

  it('resets the password, shows success, and navigates to login', async () => {
    const user = userEvent.setup();
    mockResetPassword.mockResolvedValueOnce(undefined);
    render(<ResetPassword />);

    await user.type(getPasswordInput(), 'BrandNewPass456!');
    await user.type(getConfirmInput(), 'BrandNewPass456!');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(mockResetPassword).toHaveBeenCalledWith('valid-reset-token', 'BrandNewPass456!');
    });
    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/login');
    });
  });

  // The server drops every session of the user on a reset, but the client still
  // reads as signed in; /login would bounce it to /projects until the first 401.
  it('waits for the session re-probe before it navigates to login', async () => {
    const user = userEvent.setup();
    let finishProbe!: () => void;
    mockResetPassword.mockResolvedValueOnce(undefined);
    mockRefreshUser.mockReturnValueOnce(
      new Promise<void>((resolve) => {
        finishProbe = resolve;
      })
    );
    render(<ResetPassword />);

    await user.type(getPasswordInput(), 'BrandNewPass456!');
    await user.type(getConfirmInput(), 'BrandNewPass456!');
    await user.click(getSubmitButton());

    await waitFor(() => expect(mockRefreshUser).toHaveBeenCalledTimes(1));
    // Let any navigation that does not wait for the probe happen first.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockNavigate).not.toHaveBeenCalled();

    finishProbe();

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/login'));
  });

  it('says a bad link in a toast when the answer comes after the page has gone', async () => {
    const user = userEvent.setup();
    const answer = deferred<void>();
    mockResetPassword.mockReturnValueOnce(answer.promise);
    const { unmount } = render(<ResetPassword />);
    await user.type(getPasswordInput(), 'BrandNewPass456!');
    await user.type(getConfirmInput(), 'BrandNewPass456!');
    await user.click(getSubmitButton());
    await waitFor(() => expect(mockResetPassword).toHaveBeenCalled());

    unmount();
    await act(async () => answer.reject(new HttpError('Invalid or expired reset token', 400)));

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      description: 'This reset link is invalid or has expired.',
      variant: 'destructive',
    });
  });

  describe('when the reset is refused', () => {
    const INVALID_TOKEN = 'This reset link is invalid or has expired.';
    const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';
    const FAILED = 'Your password could not be reset. Please try again.';
    const NEW_LINK = 'Request a new link';

    const submitWith = async (error: unknown) => {
      const user = userEvent.setup();
      mockResetPassword.mockRejectedValueOnce(error);
      render(<ResetPassword />);

      await user.type(getPasswordInput(), 'BrandNewPass456!');
      await user.type(getConfirmInput(), 'BrandNewPass456!');
      await user.click(getSubmitButton());

      return { user, alert: await screen.findByRole('alert') };
    };

    afterEach(() => {
      expect(mockToast).not.toHaveBeenCalled();
      expect(mockRefreshUser).not.toHaveBeenCalled();
      expect(mockNavigate).not.toHaveBeenCalled();
    });

    it.each([
      ['a network failure', new NetworkError(), UNAVAILABLE],
      ['a 500', new ServerError(), UNAVAILABLE],
      [
        'a 429 with a delay',
        new RateLimitError('Too many requests', 30),
        'Too many attempts. Please try again in 30s.',
      ],
      [
        'a 429 without one',
        new RateLimitError(),
        'Too many attempts. Please wait a moment and try again.',
      ],
    ])('keeps the answer to %s while the person types', async (_case, error, text) => {
      const { user, alert } = await submitWith(error);

      expect(alert).toHaveTextContent(text);
      expect(screen.queryByRole('link', { name: NEW_LINK })).not.toBeInTheDocument();
      await user.type(getPasswordInput(), 'x');
      expect(alert).toBeInTheDocument();
    });

    it('keeps the invalid-link answer to a 400 until the next submit', async () => {
      const { user, alert } = await submitWith(new HttpError('Invalid or expired reset token', 400));

      expect(alert).toHaveTextContent(INVALID_TOKEN);
      expect(within(alert).getByRole('link', { name: NEW_LINK })).toHaveAttribute(
        'href',
        '/forgot-password'
      );
      await user.type(getPasswordInput(), 'x');
      await user.type(getConfirmInput(), 'x');
      expect(screen.getByRole('alert')).toHaveTextContent(INVALID_TOKEN);

      mockResetPassword.mockImplementation(() => new Promise(() => {}));
      await user.click(getSubmitButton());

      await waitFor(() => expect(mockResetPassword).toHaveBeenCalledTimes(2));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it.each([409, 422])(
      'says that the reset failed, not that the link is bad, on a %s',
      async (status) => {
        const { user, alert } = await submitWith(new HttpError('Refused', status));

        expect(alert).toHaveTextContent(FAILED);
        expect(screen.queryByText(INVALID_TOKEN)).not.toBeInTheDocument();
        expect(screen.queryByRole('link', { name: NEW_LINK })).not.toBeInTheDocument();
        await user.type(getPasswordInput(), 'x');
        expect(alert).not.toBeInTheDocument();
      }
    );
  });
});
