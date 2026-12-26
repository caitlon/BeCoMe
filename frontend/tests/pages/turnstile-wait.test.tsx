import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { render } from '@tests/utils';
import { ResendVerification } from '@/components/auth/ResendVerification';
import type { TurnstileRenderOptions } from '@/lib/turnstile';
import ForgotPassword from '@/pages/ForgotPassword';
import Login from '@/pages/Login';
import Register from '@/pages/Register';

// The four forms with their real TurnstileField. Only window.turnstile is faked, so each test
// decides when a token or an error arrives.

const api = vi.hoisted(() => ({
  login: vi.fn(),
  register: vi.fn(),
  forgotPassword: vi.fn(),
  resendVerification: vi.fn(),
}));
vi.mock('@/lib/api', () => ({ api }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ login: api.login }) }));
vi.mock('@/pages/Projects', () => ({ default: () => null }));

const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({ useToast: () => ({ toast: mockToast }) }));

const PASSWORD = 'TestPass123!@#'; // pragma: allowlist secret
const FAILED = "We couldn't confirm you are human. Try again, and reload the page if it keeps failing.";
const LATE =
  'The check that you are human has not finished yet. If it asks you for something, do that first, then try again.';

const widgets = {
  render: vi.fn((_container: HTMLElement, _options: TurnstileRenderOptions) => 'widget-1'),
  reset: vi.fn(),
  remove: vi.fn(),
};
const widget = () => widgets.render.mock.calls[widgets.render.mock.calls.length - 1][1];
const mint = (token: string) => act(async () => widget().callback(token));
const advance = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

type User = ReturnType<typeof userEvent.setup>;
const type = (user: User, placeholder: string, value: string) =>
  user.type(screen.getByPlaceholderText(placeholder), value);

const forms = [
  {
    name: 'Login',
    action: 'login',
    ui: <Login />,
    send: api.login,
    button: /sign(ing)? in/i,
    fill: async (user: User) => {
      await type(user, 'you@example.com', 'ada@example.com');
      await type(user, 'Enter your password', PASSWORD);
    },
    sent: ['ada@example.com', PASSWORD],
  },
  {
    name: 'Register',
    action: 'register',
    ui: <Register />,
    send: api.register,
    button: /creat(e|ing) account/i,
    fill: async (user: User) => {
      await type(user, 'you@example.com', 'ada@example.com');
      await type(user, 'Min. 12 characters', PASSWORD);
      await type(user, 'Confirm your password', PASSWORD);
      await type(user, 'John', 'Ada');
      await type(user, 'Doe', 'Lovelace');
    },
    sent: [
      { email: 'ada@example.com', password: PASSWORD, first_name: 'Ada', last_name: 'Lovelace' },
      'en',
    ],
  },
  {
    name: 'ForgotPassword',
    action: 'password_reset',
    ui: <ForgotPassword />,
    send: api.forgotPassword,
    button: /send reset link|sending/i,
    fill: (user: User) => type(user, 'you@example.com', 'ada@example.com'),
    sent: ['ada@example.com', 'en'],
  },
  {
    name: 'ResendVerification',
    action: 'resend_verification',
    ui: <ResendVerification email="ada@example.com" password={PASSWORD} />,
    send: api.resendVerification,
    button: /resend confirmation|sending/i,
    fill: async (_user: User) => {},
    sent: ['ada@example.com', PASSWORD, 'en'],
  },
];
const [login, , , resend] = forms;

/** What the form has said: a toast on the pages that have one, plus every alert line on screen. */
const said = () => [
  mockToast.mock.calls[0]?.[0].description,
  ...screen.queryAllByRole('alert').map((line) => line.textContent),
];

/** Draws the form and its widget and fills it in; no token has arrived. */
async function open({ ui, fill }: (typeof forms)[number]) {
  const user = userEvent.setup();
  const view = render(ui);
  await waitFor(() => expect(widgets.render).toHaveBeenCalled());
  await fill(user);
  return { user, view };
}

describe('A form pressed before its bot check has a token', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'test-site-key');
    vi.stubGlobal('turnstile', widgets);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it.each(forms)('$name waits, then sends one request with what it held at the press', async (form) => {
    const { user } = await open(form);
    const button = screen.getByRole('button', { name: form.button });
    // The API refuses a token minted under any other action.
    expect(widget().action).toBe(form.action);

    await user.click(button);
    await waitFor(() => expect(button).toHaveAttribute('aria-busy', 'true'));
    await user.click(button);
    document.querySelectorAll('input').forEach((input) => {
      fireEvent.change(input, { target: { value: 'edited' } });
    });
    expect(form.send).not.toHaveBeenCalled();
    await mint('the-token');

    expect(form.send).toHaveBeenCalledTimes(1);
    expect(form.send).toHaveBeenCalledWith(...form.sent, 'the-token');
  });

  it.each(forms)('$name gives up after 15 seconds, sends nothing and can be pressed again', async (form) => {
    await open(form);
    const button = screen.getByRole('button', { name: form.button });
    vi.useFakeTimers();

    fireEvent.click(button);
    await advance(15_000);

    expect(said()).toContain(LATE);
    expect(form.send).not.toHaveBeenCalled();
    expect(screen.queryByText(/reset link is on its way/i)).not.toBeInTheDocument();
    expect(button).not.toHaveAttribute('aria-busy', 'true');

    fireEvent.click(button);
    await advance(0);
    // The old result is gone while the new press waits.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await mint('second-try');
    expect(form.send).toHaveBeenCalledWith(...form.sent, 'second-try');
  });

  it.each(forms)('$name says the check failed, sends nothing and can be pressed again', async (form) => {
    const { user } = await open(form);
    const button = screen.getByRole('button', { name: form.button });
    await user.click(button);
    await waitFor(() => expect(button).toHaveAttribute('aria-busy', 'true'));

    await act(async () => widget()['error-callback']());

    const isResend = form.name === 'ResendVerification';
    // The widget's line, and a toast on the pages that still use one.
    const toasts = isResend || form.name === 'Login' ? 0 : 1;
    expect(said()).toEqual([toasts ? FAILED : undefined, FAILED]);
    expect(mockToast).toHaveBeenCalledTimes(toasts);
    expect(form.send).not.toHaveBeenCalled();
    // A refused check is not read as an unverified account, which would offer a resend.
    expect(screen.queryAllByRole('button', { name: /resend/i })).toHaveLength(isResend ? 1 : 0);
    await user.click(button);
    await mint('second-try');
    expect(form.send).toHaveBeenCalledWith(...form.sent, 'second-try');
  });

  it('Login sends nothing when the person leaves the page during the wait', async () => {
    const { user } = await open({
      ...login,
      ui: (
        <Routes>
          <Route path="/" element={<Login />} />
          <Route path="/register" element={<p>Registration</p>} />
        </Routes>
      ),
    });
    await user.click(screen.getByRole('button', { name: login.button }));
    await screen.findByText(/signing in/i);

    await user.click(screen.getByRole('link', { name: /create one/i }));
    expect(screen.getByText('Registration')).toBeInTheDocument();
    await mint('too-late');

    expect(api.login).not.toHaveBeenCalled();
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('ResendVerification goes back to its usual error line when a sent request fails', async () => {
    api.resendVerification.mockRejectedValueOnce(new Error('boom'));
    await open(resend);
    const button = screen.getByRole('button', { name: resend.button });
    vi.useFakeTimers();
    fireEvent.click(button);
    await advance(15_000);
    await mint('the-token');

    fireEvent.click(button);
    await advance(0);

    expect(screen.getByRole('alert')).toHaveTextContent(
      'Something went wrong. Please try again in a moment.'
    );
    // The token went out with that request, so the next one needs a new one.
    expect(widgets.reset).toHaveBeenCalledWith('widget-1');
  });
});
