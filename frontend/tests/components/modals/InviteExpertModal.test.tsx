import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useState } from 'react';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { deferred } from '@tests/support/deferred';
import { render } from '@tests/utils';
import i18n from '@/i18n';
import { HttpError, ServerError } from '@/lib/errors';
import { listenToTheFocus } from '@tests/support/focus';
import { InviteExpertModal } from '@/components/modals/InviteExpertModal';

// Mock api
const mockInviteExpert = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    inviteExpert: (projectId: string, email: string) => mockInviteExpert(projectId, email),
  },
}));

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

describe('InviteExpertModal', () => {
  const defaultProps = {
    open: true,
    onOpenChange: vi.fn(),
    projectId: 'project-123',
    projectName: 'Test Research Project',
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getEmailInput = () => screen.getByPlaceholderText('expert@example.com');
  const getSubmitButton = () => screen.getByRole('button', { name: 'Invite' });

  it('renders project name in modal', () => {
    render(<InviteExpertModal {...defaultProps} />);

    expect(screen.getByText('Test Research Project')).toBeInTheDocument();
  });

  it('renders email input field', () => {
    render(<InviteExpertModal {...defaultProps} />);

    expect(getEmailInput()).toBeInTheDocument();
  });

  it('shows no email error when the empty field is left before any submit attempt', async () => {
    const user = userEvent.setup();
    render(<InviteExpertModal {...defaultProps} />);

    await user.click(getEmailInput());
    await user.tab();
    await act(async () => {});

    expect(screen.queryByText(/invalid.*email/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/email.*required/i)).not.toBeInTheDocument();
    expect(getEmailInput()).not.toHaveAttribute('aria-invalid', 'true');
  });

  it('asks for the email when the form is submitted with it empty', async () => {
    const user = userEvent.setup();
    render(<InviteExpertModal {...defaultProps} />);

    await user.click(getSubmitButton());

    expect(await screen.findByText('Email is required')).toBeInTheDocument();
    expect(screen.queryByText(/invalid.*email/i)).not.toBeInTheDocument();
    expect(getEmailInput()).toHaveAttribute('aria-invalid', 'true');
    expect(mockInviteExpert).not.toHaveBeenCalled();
  });

  it('shows validation error for invalid email', async () => {
    const user = userEvent.setup();
    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'invalid-email');
    await user.tab();

    await waitFor(() => {
      expect(screen.getByText(/invalid.*email/i)).toBeInTheDocument();
    });
  });

  it('shows loading state during submission', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockImplementation(() => new Promise(() => {}));

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Inviting...' })).toHaveAttribute(
        'aria-disabled',
        'true'
      );
    });
  });

  it('stays open while the invitation is sent, and says in the same opening that it went out', async () => {
    const invitation = deferred<void>();
    mockInviteExpert.mockReturnValueOnce(invitation.promise);
    const user = userEvent.setup();
    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@example.com');
    await user.click(getSubmitButton());
    await waitFor(() => expect(mockInviteExpert).toHaveBeenCalledTimes(1));

    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(defaultProps.onOpenChange).not.toHaveBeenCalled();

    await act(async () => invitation.resolve());
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(defaultProps.onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  });

  it('ignores a re-entrant submit from a double-click (calls the API only once)', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockImplementation(() => new Promise(() => {}));

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');

    const button = getSubmitButton();
    // Two synchronous submits, mirroring a rapid double-click: the isLoading
    // state update from the first submit has not re-rendered (and disabled
    // the button) by the time the second submit event fires.
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => {
      expect(mockInviteExpert).toHaveBeenCalledTimes(1);
    });
  });

  it('calls api.inviteExpert with correct params', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'newexpert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(mockInviteExpert).toHaveBeenCalledWith('project-123', 'newexpert@test.com');
    });
  });

  it('shows success state after successful invite', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText('Invitation created')).toBeInTheDocument();
    });
  });

  it('states in English that no email is sent and where the invitation appears', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    expect(await screen.findByText('Invitation created')).toBeInTheDocument();
    expect(
      screen.getByText(
        'The invitation is not sent by email. The expert will see it in their "Invitations" tab.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByText(/sent!/i)).not.toBeInTheDocument();
  });

  it('states in Czech that no email is sent and where the invitation appears', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});

    await i18n.changeLanguage('cs');
    try {
      render(<InviteExpertModal {...defaultProps} />);

      await user.type(getEmailInput(), 'expert@test.com');
      await user.click(screen.getByRole('button', { name: 'Pozvat' }));

      expect(await screen.findByText('Pozvánka vytvořena')).toBeInTheDocument();
      expect(
        screen.getByText('Pozvánka se neposílá e-mailem. Expert ji uvidí v záložce "Pozvánky".')
      ).toBeInTheDocument();
      expect(screen.queryByText(/odeslána/i)).not.toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('names the action after what it does in Czech, while loading and on a fallback error', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockRejectedValueOnce('network timeout');

    await i18n.changeLanguage('cs');
    try {
      const { unmount } = render(<InviteExpertModal {...defaultProps} />);

      await user.type(getEmailInput(), 'expert@test.com');
      await user.click(screen.getByRole('button', { name: 'Pozvat' }));

      expect(await screen.findByRole('alert')).toHaveTextContent('Nepodařilo se vytvořit pozvánku');
      unmount();

      mockInviteExpert.mockImplementation(() => new Promise(() => {}));
      render(<InviteExpertModal {...defaultProps} />);

      await user.type(getEmailInput(), 'expert@test.com');
      await user.click(screen.getByRole('button', { name: 'Pozvat' }));

      expect(
        await screen.findByRole('button', { name: 'Vytváření pozvánky...' })
      ).toHaveAttribute('aria-disabled', 'true');
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('shows the Czech text, not the English API detail, when the invitee is unknown', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockRejectedValueOnce(
      new HttpError('No user found with this email', 404, 'invitee_not_found')
    );

    await i18n.changeLanguage('cs');
    try {
      render(<InviteExpertModal {...defaultProps} />);

      await user.type(getEmailInput(), 'nobody@example.com');
      await user.click(screen.getByRole('button', { name: 'Pozvat' }));

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Tento e-mail nepatří žádnému účtu. Požádejte experta, ať se nejdřív zaregistruje.'
      );
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('shows invite another button on success', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /invite another/i })).toBeInTheDocument();
    });
  });

  it('invite another resets form to input state', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});

    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /invite another/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /invite another/i }));

    await waitFor(() => {
      expect(screen.getByPlaceholderText('expert@example.com')).toBeInTheDocument();
    });
  });

  it('puts the focus in the e-mail field on "Invite Another"', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});
    render(<InviteExpertModal {...defaultProps} />);

    await user.type(getEmailInput(), 'expert@test.com');
    getSubmitButton().focus();
    await user.keyboard('{Enter}');

    (await screen.findByRole('button', { name: 'Invite Another' })).focus();
    await user.keyboard('{Enter}');

    expect(document.activeElement).toBe(getEmailInput());
    expect(getEmailInput()).toHaveValue('');
  });

  it('gives the focus back to the opener when closed after a success, and leaves it there', async () => {
    const user = userEvent.setup();
    mockInviteExpert.mockResolvedValueOnce({});
    function Opener() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open the dialog
          </button>
          <InviteExpertModal {...defaultProps} open={open} onOpenChange={setOpen} />
        </>
      );
    }
    render(<Opener />);
    const opener = screen.getByRole('button', { name: 'Open the dialog' });

    opener.focus();
    await user.keyboard('{Enter}');
    await user.type(getEmailInput(), 'expert@test.com');
    getSubmitButton().focus();
    await user.keyboard('{Enter}');
    (await screen.findByRole('button', { name: 'Done' })).focus();
    await user.keyboard('{Enter}');

    await waitFor(() => expect(document.activeElement).toBe(opener));
    // The dialog resets itself 200 ms after closing.
    await act(() => new Promise((resolve) => setTimeout(resolve, 300)));
    expect(document.activeElement).toBe(opener);
  });

  it('does not call api when projectId is undefined', async () => {
    const user = userEvent.setup();
    render(
      <InviteExpertModal open={true} onOpenChange={vi.fn()} projectName="Test" />
    );

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(mockInviteExpert).not.toHaveBeenCalled();
    });
  });

  it('calls onOpenChange(false) when clicking Done on success state', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    mockInviteExpert.mockResolvedValueOnce({});

    render(<InviteExpertModal {...defaultProps} onOpenChange={onOpenChange} />);

    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText('Invitation created')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /done/i }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('handleClose setTimeout resets success state and form after delay', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    mockInviteExpert.mockResolvedValueOnce({});

    const { rerender } = render(
      <InviteExpertModal {...defaultProps} onOpenChange={onOpenChange} />
    );

    // Submit to reach success state
    await user.type(getEmailInput(), 'expert@test.com');
    await user.click(getSubmitButton());

    await waitFor(() => {
      expect(screen.getByText('Invitation created')).toBeInTheDocument();
    });

    // Click Done, which triggers handleClose with setTimeout(200ms)
    await user.click(screen.getByRole('button', { name: /done/i }));

    // Wait for the setTimeout(200ms) callback to fire
    await new Promise((r) => setTimeout(r, 300));

    // Rerender with open=true, where the form should show (not success state)
    rerender(<InviteExpertModal {...defaultProps} open={true} onOpenChange={onOpenChange} />);

    expect(screen.getByPlaceholderText('expert@example.com')).toBeInTheDocument();
  });
});

describe('InviteExpertModal - an invitation sent wrongly', () => {
  const props = { open: true, onOpenChange: vi.fn(), projectId: 'p1', projectName: 'Study' };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  const getEmail = () => screen.getByPlaceholderText('expert@example.com');
  const getInvite = () => screen.getByRole('button', { name: 'Invite' });

  it('requires the address and says what the star means', () => {
    render(<InviteExpertModal {...props} />);

    expect(getEmail()).toBeRequired();
    expect(screen.getByText('Fields marked * are required.')).toBeInTheDocument();
  });

  // The field is left empty first, where its error is held back until a submit.
  it.each([
    ['as it opened', async () => {}],
    [
      'after the field was left empty',
      async (user: ReturnType<typeof userEvent.setup>) => {
        await user.click(getEmail());
        await user.tab();
      },
    ],
  ])('shows the missing address on a press of the empty form, %s', async (_case, before) => {
    const user = userEvent.setup();
    render(<InviteExpertModal {...props} />);
    await before(user);
    const heard = listenToTheFocus();

    await user.click(getInvite());

    await waitFor(() => expect(getEmail()).toHaveFocus());
    expect(heard[heard.length - 1]).toBe('Email is required');
    expect(screen.getByRole('dialog')).toContainElement(getEmail());
    expect(
      screen.getByText("This form can't be sent yet. Check the field marked above.")
    ).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockInviteExpert).not.toHaveBeenCalled();
  });

  it.each([
    ['an error with words of its own', new Error('User already invited'), 'User already invited'],
    ['a value that is no error', 'network timeout', 'Failed to create the invitation'],
  ])('says %s above the buttons, without a toast', async (_case, error, text) => {
    const user = userEvent.setup();
    mockInviteExpert.mockRejectedValueOnce(error);
    render(<InviteExpertModal {...props} />);
    await user.type(getEmail(), 'expert@test.com');

    await user.click(getInvite());

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(text);
    expect(alert.nextElementSibling).toContainElement(getInvite());
    expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement);
    expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('drops a refusal once the address is changed, and keeps an outage', async () => {
    const user = userEvent.setup();
    mockInviteExpert
      .mockRejectedValueOnce(new HttpError('Refused', 409, 'already_member'))
      .mockRejectedValueOnce(new ServerError());
    render(<InviteExpertModal {...props} />);
    await user.type(getEmail(), 'expert@test.com');

    await user.click(getInvite());
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await user.type(getEmail(), 'm');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(getInvite());
    const outage = await screen.findByRole('alert');
    await user.type(getEmail(), 'm');
    expect(outage).toBeInTheDocument();
  });

  // Browser Back takes the page and its dialog away with the request still out.
  it('tells a refusal that comes after the dialog has gone in a toast', async () => {
    const user = userEvent.setup();
    const invitation = deferred<never>();
    mockInviteExpert.mockReturnValueOnce(invitation.promise);
    const { unmount } = render(<InviteExpertModal {...props} />);
    await user.type(getEmail(), 'expert@test.com');
    await user.click(getInvite());

    unmount();
    await act(async () => invitation.reject(new HttpError('Refused', 409, 'already_member')));

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      description: 'This account is already a member of the project.',
      variant: 'destructive',
    });
  });

  it.each([
    ['Escape', (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Escape}')],
    [
      'Cancel',
      (user: ReturnType<typeof userEvent.setup>) =>
        user.click(screen.getByRole('button', { name: 'Cancel' })),
    ],
  ])('opens without the old refusal after it was closed by %s', async (_case, close) => {
    const user = userEvent.setup();
    mockInviteExpert.mockRejectedValueOnce(new ServerError());
    function Opener() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open the dialog
          </button>
          <InviteExpertModal {...props} open={open} onOpenChange={setOpen} />
        </>
      );
    }
    render(<Opener />);
    await user.click(screen.getByRole('button', { name: 'Open the dialog' }));
    await user.type(getEmail(), 'expert@test.com');
    await user.click(getInvite());
    expect(await screen.findByRole('alert')).toBeInTheDocument();

    await close(user);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    // The dialog resets itself 200 ms after closing.
    await act(() => new Promise((resolve) => setTimeout(resolve, 300)));
    await user.click(screen.getByRole('button', { name: 'Open the dialog' }));

    expect(getEmail()).toHaveValue('');
    expect(screen.queryByText(/temporarily unavailable/i)).not.toBeInTheDocument();
  });
});
