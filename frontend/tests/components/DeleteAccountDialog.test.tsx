import { describe, it, expect, vi, beforeEach, onTestFinished } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import i18n from '@/i18n';
import { deferred, type Deferred } from '@tests/support/deferred';
import { projectRows } from '@tests/support/project-rows';
import { createMember, createProjectWithRole } from '@tests/factories/project';
import { DeleteAccountDialog } from '@/components/modals/DeleteAccountDialog';
import { HttpError, RateLimitError } from '@/lib/errors';
import type { Member, ProjectWithRole } from '@/types/api';

const mockApi = {
  getProjects: vi.fn(),
  getMembers: vi.fn(),
  deleteAccount: vi.fn(),
};
vi.mock('@/lib/api', () => ({
  api: {
    getProjects: (...args: unknown[]) => mockApi.getProjects(...args),
    getMembers: (id: string) => mockApi.getMembers(id),
    deleteAccount: (password: string, dispositions: unknown) =>
      mockApi.deleteAccount(password, dispositions),
  },
}));

const CURRENT_USER_ID = 'owner-1';
const PASSWORD = 'my-password'; // pragma: allowlist secret

function ownedProject(overrides: Partial<ProjectWithRole> = {}): ProjectWithRole {
  return createProjectWithRole({
    id: 'proj-1',
    name: 'Owned Project',
    admin_id: CURRENT_USER_ID,
    member_count: 2,
    ...overrides,
  });
}

function member(overrides: Partial<Member> = {}): Member {
  return createMember({ user_id: 'member-1', first_name: 'Jane', last_name: 'Roe', ...overrides });
}

function renderDialog(onConfirmed = vi.fn().mockResolvedValue(undefined)) {
  render(
    <DeleteAccountDialog
      open
      onOpenChange={vi.fn()}
      currentUserId={CURRENT_USER_ID}
      onConfirmed={onConfirmed}
    />
  );
  return { onConfirmed };
}

const OPINIONS_LINE =
  'Your opinions are removed from every project that remains, including those you hand over, and the results there are calculated again without them.';
const NO_ANSWER = 'Choose what happens';
const DELETE_IT = 'Delete this project';

/** Picks what happens to one project in its list. */
async function answer(user: ReturnType<typeof userEvent.setup>, project: string, option: string) {
  await user.click(await screen.findByRole('combobox', { name: project }));
  await user.click(await screen.findByRole('option', { name: option }));
}

/** Types the password once the dialog has loaded, then returns the confirm button. */
async function fillPassword(user: ReturnType<typeof userEvent.setup>, password = PASSWORD) {
  await user.type(await screen.findByLabelText('Current Password'), password);
  return screen.getByRole('button', { name: 'Delete My Account' });
}

describe('DeleteAccountDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getProjects.mockResolvedValue([]);
    mockApi.getMembers.mockResolvedValue([]);
    mockApi.deleteAccount.mockResolvedValue(undefined);
  });

  it('asks as an alert dialog with the focus on Cancel', async () => {
    renderDialog();

    const question = screen.getByRole('alertdialog', { name: 'Delete Account?' });
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    // Already while the projects load: a screen reader reads it once, at the opening.
    expect(question).toHaveAccessibleDescription(
      `Are you sure you want to delete your account? ${OPINIONS_LINE} This action cannot be undone`
    );
    expect(await screen.findByLabelText('Current Password')).toBeInTheDocument();
  });

  it('closes once when Cancel is pressed', async () => {
    const onOpenChange = vi.fn();
    const user = userEvent.setup();
    render(
      <DeleteAccountDialog
        open
        onOpenChange={onOpenChange}
        currentUserId={CURRENT_USER_ID}
        onConfirmed={vi.fn()}
      />
    );
    await screen.findByLabelText('Current Password');

    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  });

  it('deletes with no dispositions when the user owns nothing', async () => {
    const user = userEvent.setup();
    const { onConfirmed } = renderDialog();

    const confirm = await fillPassword(user);
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith(PASSWORD, []);
      expect(onConfirmed).toHaveBeenCalled();
    });
  });

  it('says what happens to the opinions of a person with projects too', async () => {
    mockApi.getProjects.mockResolvedValue([ownedProject()]);
    renderDialog();

    await screen.findByText('Owned Project');

    expect(screen.getByText(OPINIONS_LINE)).toBeInTheDocument();
  });

  it.each([
    ['another member', [member()]],
    ['nobody to hand it to', []],
  ])('sends nothing while the only project, with %s, has no answer', async (_name, members) => {
    mockApi.getProjects.mockResolvedValue([ownedProject()]);
    mockApi.getMembers.mockResolvedValue(members);
    const user = userEvent.setup();
    renderDialog();

    const confirm = await fillPassword(user);
    const list = screen.getByRole('combobox', { name: 'Owned Project' });
    expect(list).toHaveTextContent(NO_ANSWER);
    expect(list).toBeRequired();
    expect(confirm).toBeDisabled();
    await user.click(confirm);
    await user.type(screen.getByLabelText('Current Password'), '{Enter}');
    // Past the disabled button: the form itself holds the request back.
    fireEvent.submit(confirm.closest('form')!);
    expect(mockApi.deleteAccount).not.toHaveBeenCalled();

    await answer(user, 'Owned Project', DELETE_IT);
    expect(confirm).toBeEnabled();
    await user.click(confirm);

    expect(mockApi.deleteAccount).toHaveBeenCalledExactlyOnceWith(PASSWORD, [
      { project_id: 'proj-1', action: 'delete' },
    ]);
  });

  it('waits for the answer of the second project and sends both on Enter', async () => {
    mockApi.getProjects.mockResolvedValue([
      ownedProject({ id: 'proj-1', name: 'Flood protection' }),
      ownedProject({ id: 'proj-2', name: 'Bus network' }),
    ]);
    mockApi.getMembers.mockResolvedValue([member()]);
    const user = userEvent.setup();
    renderDialog();
    const confirm = await fillPassword(user);

    await answer(user, 'Bus network', 'Transfer to Jane Roe');
    expect(screen.getByRole('combobox', { name: 'Flood protection' })).toHaveTextContent(NO_ANSWER);
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText('Current Password'), '{Enter}');
    fireEvent.submit(confirm.closest('form')!);
    expect(mockApi.deleteAccount).not.toHaveBeenCalled();

    await answer(user, 'Flood protection', DELETE_IT);
    await user.type(screen.getByLabelText('Current Password'), '{Enter}');

    expect(mockApi.deleteAccount).toHaveBeenCalledExactlyOnceWith(PASSWORD, [
      { project_id: 'proj-1', action: 'delete' },
      { project_id: 'proj-2', action: 'transfer', new_admin_id: 'member-1' },
    ]);
  });

  it('shows an inline error and keeps the user when deletion fails', async () => {
    mockApi.deleteAccount.mockRejectedValueOnce(new Error('boom'));
    const user = userEvent.setup();
    const { onConfirmed } = renderDialog();

    const confirm = await fillPassword(user);
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    // The line of an error: an icon beside the text, as under a field.
    expect((await screen.findByRole('alert')).querySelector('svg')).toBeInTheDocument();
    expect(onConfirmed).not.toHaveBeenCalled();
  });

  it('shows a failed load of the projects as the line of an error', async () => {
    mockApi.getProjects.mockRejectedValue(new Error('boom'));
    renderDialog();

    const alert = await screen.findByRole('alert');

    expect(alert).toHaveTextContent('Could not load your projects. Please try again.');
    expect(alert.querySelector('svg')).toBeInTheDocument();
  });

  it('offers the members of a regular project as new organizers', async () => {
    mockApi.getProjects.mockResolvedValue([ownedProject()]);
    mockApi.getMembers.mockResolvedValue([member()]);
    const user = userEvent.setup();
    renderDialog();

    await user.click(await screen.findByRole('combobox'));

    expect(await screen.findByRole('option', { name: 'Delete this project' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Transfer to Jane Roe' })).toBeInTheDocument();
  });

  it('offers only deletion for the example project, whose other members are demo experts', async () => {
    mockApi.getProjects.mockResolvedValue([ownedProject({ is_example: true })]);
    mockApi.getMembers.mockResolvedValue([
      member({ user_id: 'demo-1', first_name: 'Demo', last_name: 'Expert' }),
    ]);
    const user = userEvent.setup();
    renderDialog();

    await user.click(await screen.findByRole('combobox'));

    expect(await screen.findByRole('option', { name: 'Delete this project' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /Transfer to/ })).not.toBeInTheDocument();
    expect(mockApi.getMembers).not.toHaveBeenCalled();
  });

  it('names each list after its project', async () => {
    mockApi.getProjects.mockResolvedValue([
      ownedProject({ id: 'proj-1', name: 'Flood protection' }),
      ownedProject({ id: 'proj-2', name: 'Bus network' }),
    ]);
    renderDialog();

    expect(await screen.findByRole('combobox', { name: 'Flood protection' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Bus network' })).toBeInTheDocument();
  });

  it('asks for the members of the regular project only', async () => {
    mockApi.getProjects.mockResolvedValue([
      ownedProject({ id: 'example-1', name: 'Example Project', is_example: true }),
      ownedProject({ id: 'proj-2', name: 'Regular Project' }),
    ]);
    mockApi.getMembers.mockResolvedValue([member()]);
    const user = userEvent.setup();
    renderDialog();

    expect(await screen.findByText('Regular Project')).toBeInTheDocument();
    expect(mockApi.getMembers).toHaveBeenCalledTimes(1);
    expect(mockApi.getMembers).toHaveBeenCalledWith('proj-2');

    await answer(user, 'Example Project', DELETE_IT);
    await answer(user, 'Regular Project', DELETE_IT);
    const confirm = await fillPassword(user);
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith(PASSWORD, [
        { project_id: 'example-1', action: 'delete' },
        { project_id: 'proj-2', action: 'delete' },
      ]);
    });
  });

  it.each([
    [
      new HttpError('English server detail', 422, 'invalid_project_disposition'),
      'One of the chosen new organizers cannot take over the project. Choose another member or delete the project.',
    ],
    [
      new HttpError('English server detail', 409, 'account_has_owned_projects'),
      'Your projects changed while this dialog was open. Close it and try again.',
    ],
    [
      new HttpError('English server detail', 422, 'some_other_code'),
      'Account deletion failed. Please try again.',
    ],
  ])('shows the translated line for a refused deletion (%s)', async (error, message) => {
    mockApi.deleteAccount.mockRejectedValueOnce(error);
    const user = userEvent.setup();
    const { onConfirmed } = renderDialog();

    const confirm = await fillPassword(user);
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.getByLabelText('Current Password')).toHaveAttribute('aria-invalid', 'false');
    expect(onConfirmed).not.toHaveBeenCalled();
  });

  it.each([
    ['account_has_owned_projects', 'Your projects changed while this dialog was open. Close it and try again.'],
    ['current_password_incorrect', 'Current password is incorrect'],
  ])('clears the message of a deletion refused with %s when the dialog is reopened', async (code, message) => {
    mockApi.deleteAccount.mockRejectedValueOnce(new HttpError('English server detail', 409, code));
    const user = userEvent.setup();
    const props = {
      onOpenChange: vi.fn(),
      currentUserId: CURRENT_USER_ID,
      onConfirmed: vi.fn().mockResolvedValue(undefined),
    };
    const { rerender } = render(<DeleteAccountDialog open {...props} />);

    const confirm = await fillPassword(user);
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);
    expect(await screen.findByRole('alert')).toHaveTextContent(message);

    rerender(<DeleteAccountDialog open={false} {...props} />);
    rerender(<DeleteAccountDialog open {...props} />);

    await waitFor(() => expect(mockApi.getProjects).toHaveBeenCalledTimes(2));
    expect(await screen.findByLabelText('Current Password')).toHaveValue('');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the confirm button disabled until a password is typed', async () => {
    const user = userEvent.setup();
    renderDialog();

    const field = await screen.findByLabelText('Current Password');
    const confirm = screen.getByRole('button', { name: 'Delete My Account' });
    expect(confirm).toBeDisabled();
    expect(field).toHaveAttribute('required');

    await user.type(field, 'x');
    expect(confirm).toBeEnabled();

    await user.clear(field);
    expect(confirm).toBeDisabled();
  });

  it('sends the typed password with the dispositions', async () => {
    mockApi.getProjects.mockResolvedValue([ownedProject()]);
    mockApi.getMembers.mockResolvedValue([member()]);
    const user = userEvent.setup();
    renderDialog();

    await answer(user, 'Owned Project', DELETE_IT);
    const confirm = await fillPassword(user, 'Secret Pass 1!');
    await user.click(confirm);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith('Secret Pass 1!', [
        { project_id: 'proj-1', action: 'delete' },
      ]);
    });
  });

  it('submits when Enter is pressed in the password field', async () => {
    const user = userEvent.setup();
    const { onConfirmed } = renderDialog();

    await user.type(await screen.findByLabelText('Current Password'), `${PASSWORD}{Enter}`);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith(PASSWORD, []);
      expect(onConfirmed).toHaveBeenCalled();
    });
  });

  it('does not submit on Enter while the password is empty', async () => {
    const user = userEvent.setup();
    renderDialog();

    await user.type(await screen.findByLabelText('Current Password'), '{Enter}');

    expect(mockApi.deleteAccount).not.toHaveBeenCalled();
  });

  it('shows the wrong-password message and keeps the dialog and its input after a refusal', async () => {
    mockApi.deleteAccount.mockRejectedValueOnce(
      new HttpError('Current password is incorrect', 400, 'current_password_incorrect')
    );
    const user = userEvent.setup();
    const { onConfirmed } = renderDialog();

    const confirm = await fillPassword(user, 'wrong-one');
    await user.click(confirm);

    expect(await screen.findByRole('alert')).toHaveTextContent('Current password is incorrect');
    expect(onConfirmed).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Current Password')).toHaveValue('wrong-one');
    expect(screen.getByRole('button', { name: 'Delete My Account' })).toBeEnabled();
  });

  const WRONG = 'Current password is incorrect';
  const HINT = 'Enter your password to confirm.';

  const refuseThePassword = async () => {
    mockApi.deleteAccount.mockRejectedValueOnce(
      new HttpError('English server detail', 400, 'current_password_incorrect')
    );
    const user = userEvent.setup();
    renderDialog();
    const field = await screen.findByLabelText('Current Password');
    await user.type(field, 'wrong-one{Enter}');
    await screen.findByRole('alert');
    return { user, field };
  };

  it('tells a wrong password at its field alone and leaves the focus there', async () => {
    const { field } = await refuseThePassword();

    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent(WRONG);
    expect(screen.getByRole('alert').querySelector('svg')).toBeInTheDocument();
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveAccessibleDescription(`${WRONG} ${HINT}`);
    expect(field).toHaveFocus();
  });

  it('drops the error of the password as soon as the password changes', async () => {
    const { user, field } = await refuseThePassword();

    await user.type(field, 'x');

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(field).toHaveAttribute('aria-invalid', 'false');
    expect(field).toHaveAccessibleDescription(HINT);
  });

  it('drops the error of the password when the same one is sent again and refused otherwise', async () => {
    const { user, field } = await refuseThePassword();
    mockApi.deleteAccount.mockRejectedValueOnce(new RateLimitError('Too many requests', 30));

    await user.keyboard('{Enter}');

    expect(await screen.findByText('Too many attempts. Please try again in 30s.')).toBeInTheDocument();
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(field).toHaveAttribute('aria-invalid', 'false');
  });

  it('says the wrong password in the other language once the page is switched to it', async () => {
    const { field } = await refuseThePassword();

    try {
      await act(async () => {
        await i18n.changeLanguage('cs');
      });

      expect(screen.getByRole('alert')).toHaveTextContent('Současné heslo není správné');
      expect(field).toHaveAccessibleDescription(
        'Současné heslo není správné Pro potvrzení zadejte své heslo.'
      );
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('stays open while the deletion is sent, and shows its refusal in the same opening', async () => {
    const deletion = deferred<void>();
    mockApi.deleteAccount.mockReturnValueOnce(deletion.promise);
    mockApi.getProjects.mockResolvedValue([ownedProject()]);
    const onOpenChange = vi.fn();
    const user = userEvent.setup();
    render(
      <DeleteAccountDialog
        open
        onOpenChange={onOpenChange}
        currentUserId={CURRENT_USER_ID}
        onConfirmed={vi.fn()}
      />
    );
    await answer(user, 'Owned Project', DELETE_IT);
    await user.click(await fillPassword(user));
    expect(mockApi.deleteAccount).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('combobox')).toBeDisabled();

    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(onOpenChange).not.toHaveBeenCalled();

    await act(async () => deletion.reject(new HttpError('wrong', 400, 'current_password_incorrect')));
    expect(screen.getByRole('alert')).toHaveTextContent('Current password is incorrect');
    expect(screen.getByRole('alertdialog')).toContainElement(document.activeElement as HTMLElement);
    expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled();
    expect(screen.getByRole('combobox')).toBeEnabled();

    await user.keyboard('{Escape}');
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  });

  it('accepts a retyped password after a refusal', async () => {
    mockApi.deleteAccount
      .mockRejectedValueOnce(
        new HttpError('Current password is incorrect', 400, 'current_password_incorrect')
      )
      .mockResolvedValueOnce(undefined);
    const user = userEvent.setup();
    const { onConfirmed } = renderDialog();

    // GIVEN a refused attempt with a wrong password
    await user.click(await fillPassword(user, 'wrong-one'));
    expect(await screen.findByRole('alert')).toBeInTheDocument();

    // WHEN the user retypes the correct password and submits again
    await user.clear(screen.getByLabelText('Current Password'));
    await user.type(screen.getByLabelText('Current Password'), PASSWORD);
    await user.click(screen.getByRole('button', { name: 'Delete My Account' }));

    // THEN the refusal is gone and the corrected password went through
    await waitFor(() => expect(onConfirmed).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockApi.deleteAccount).toHaveBeenLastCalledWith(PASSWORD, []);
  });

  it('starts every opening with no answer, not with a stale transfer', async () => {
    mockApi.getProjects.mockResolvedValue([ownedProject()]);
    mockApi.getMembers.mockResolvedValue([member()]);
    mockApi.deleteAccount.mockRejectedValueOnce(
      new HttpError('English server detail', 422, 'invalid_project_disposition')
    );
    const user = userEvent.setup();
    const props = {
      onOpenChange: vi.fn(),
      currentUserId: CURRENT_USER_ID,
      onConfirmed: vi.fn().mockResolvedValue(undefined),
    };
    const { rerender } = render(<DeleteAccountDialog open {...props} />);

    // GIVEN a transfer to Jane that the API refuses
    await user.click(await screen.findByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: 'Transfer to Jane Roe' }));
    await user.click(await fillPassword(user));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(mockApi.deleteAccount).toHaveBeenLastCalledWith(PASSWORD, [
      { project_id: 'proj-1', action: 'transfer', new_admin_id: 'member-1' },
    ]);

    // WHEN the dialog is closed and reopened after Jane has left the project
    mockApi.getMembers.mockResolvedValue([]);
    rerender(<DeleteAccountDialog open={false} {...props} />);
    rerender(<DeleteAccountDialog open {...props} />);

    // THEN the project has no answer again and nothing can be sent before it gets one
    await waitFor(() => expect(mockApi.getProjects).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('combobox')).toHaveTextContent(NO_ANSWER);
    const confirm = await fillPassword(user);
    expect(confirm).toBeDisabled();
    await answer(user, 'Owned Project', DELETE_IT);
    await user.click(confirm);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenLastCalledWith(PASSWORD, [
        { project_id: 'proj-1', action: 'delete' },
      ]);
    });
  });

  describe('opened again', () => {
    const props = {
      onOpenChange: vi.fn(),
      currentUserId: CURRENT_USER_ID,
      onConfirmed: vi.fn().mockResolvedValue(undefined),
    };

    /** Opens the dialog, closes it and opens it again, with both loads still out. */
    function openTwice() {
      const first = deferred<ProjectWithRole[]>();
      const second = deferred<ProjectWithRole[]>();
      mockApi.getProjects.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
      const { rerender } = render(<DeleteAccountDialog open {...props} />);
      rerender(<DeleteAccountDialog open={false} {...props} />);
      rerender(<DeleteAccountDialog open {...props} />);
      return { first, second };
    }

    it('keeps its own projects and members when the members of the first opening come last', async () => {
      const oldMembers = deferred<Member[]>();
      mockApi.getProjects
        .mockResolvedValueOnce([ownedProject({ id: 'proj-old', name: 'Old Project' })])
        .mockResolvedValueOnce([ownedProject({ name: 'New Project' })]);
      mockApi.getMembers.mockImplementation((id: string) =>
        id === 'proj-old' ? oldMembers.promise : Promise.resolve([member()])
      );
      const user = userEvent.setup();
      const { rerender } = render(<DeleteAccountDialog open {...props} />);
      await waitFor(() => expect(mockApi.getMembers).toHaveBeenCalledWith('proj-old'));
      rerender(<DeleteAccountDialog open={false} {...props} />);
      rerender(<DeleteAccountDialog open {...props} />);
      expect(await screen.findByText('New Project')).toBeInTheDocument();

      await act(async () => oldMembers.resolve([]));

      expect(screen.queryByText('Old Project')).not.toBeInTheDocument();
      expect(screen.getByText('New Project')).toBeInTheDocument();
      await user.click(screen.getByRole('combobox'));
      expect(await screen.findByRole('option', { name: 'Transfer to Jane Roe' })).toBeInTheDocument();
    });

    it('asks for no members once the dialog has closed', async () => {
      const load = deferred<ProjectWithRole[]>();
      mockApi.getProjects.mockReturnValueOnce(load.promise);
      const { rerender } = render(<DeleteAccountDialog open {...props} />);
      rerender(<DeleteAccountDialog open={false} {...props} />);

      await act(async () => load.resolve([ownedProject()]));

      expect(mockApi.getMembers).not.toHaveBeenCalled();
    });

    it.each([
      ['brings a list', (load: Deferred<ProjectWithRole[]>) => load.resolve([ownedProject()])],
      ['fails', (load: Deferred<ProjectWithRole[]>) => load.reject(new Error('offline'))],
    ])('goes on loading when the load of the first opening %s', async (_name, settle) => {
      const { first, second } = openTwice();

      await act(async () => settle(first));

      expect(screen.getByRole('status', { name: 'Loading' })).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      await act(async () => second.resolve([]));
      expect(await screen.findByLabelText('Current Password')).toBeInTheDocument();
      expect(screen.queryByText('Owned Project')).not.toBeInTheDocument();
    });

    it('logs no failure of a load whose dialog has closed', async () => {
      const logged = vi.spyOn(console, 'error').mockImplementation(() => {});
      onTestFinished(() => logged.mockRestore());
      const load = deferred<ProjectWithRole[]>();
      mockApi.getProjects.mockReturnValueOnce(load.promise);
      const { rerender } = render(<DeleteAccountDialog open {...props} />);
      rerender(<DeleteAccountDialog open={false} {...props} />);

      await act(async () => load.reject(new Error('offline')));

      expect(logged).not.toHaveBeenCalled();
    });

    it('shows no project of the first opening when its own load fails', async () => {
      mockApi.getProjects
        .mockResolvedValueOnce([ownedProject()])
        .mockRejectedValueOnce(new Error('offline'));
      const { rerender } = render(<DeleteAccountDialog open {...props} />);
      expect(await screen.findByText('Owned Project')).toBeInTheDocument();

      rerender(<DeleteAccountDialog open={false} {...props} />);
      rerender(<DeleteAccountDialog open {...props} />);

      expect(await screen.findByRole('alert')).toBeInTheDocument();
      expect(screen.queryByText('Owned Project')).not.toBeInTheDocument();
    });
  });

  it('offers an owned project from the second page and sends it in the dispositions', async () => {
    mockApi.getProjects
      .mockResolvedValueOnce(projectRows(100))
      .mockResolvedValueOnce([ownedProject({ id: 'proj-late', name: 'Late Project' })]);
    const user = userEvent.setup();
    renderDialog();

    expect(await screen.findByText('Late Project')).toBeInTheDocument();
    expect(mockApi.getProjects).toHaveBeenLastCalledWith({ limit: 100, cursor: 'cursor-99' });
    await answer(user, 'Late Project', DELETE_IT);
    await user.click(await fillPassword(user));

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith(PASSWORD, [
        { project_id: 'proj-late', action: 'delete' },
      ]);
    });
  });

  it.each([
    { page: 'first', pagesBefore: [] },
    { page: 'second', pagesBefore: [projectRows(100)] },
  ])('reports a load error and blocks deletion when the $page page fails', async ({ pagesBefore }) => {
    pagesBefore.forEach((rows) => mockApi.getProjects.mockResolvedValueOnce(rows));
    mockApi.getProjects.mockRejectedValueOnce(new Error('offline'));
    renderDialog();

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete My Account' })).toBeDisabled();
    expect(screen.queryByLabelText('Current Password')).not.toBeInTheDocument();
    expect(mockApi.deleteAccount).not.toHaveBeenCalled();
  });

  it('shows an accessible loading status while owned projects load', () => {
    mockApi.getProjects.mockReturnValue(new Promise(() => {}));
    renderDialog();

    // Exact match, not a substring regex: pins the resolved a11y.loading
    // translation so a broken i18n key (e.g. "aria.loading") fails loudly
    // instead of accidentally matching on its own literal text.
    expect(screen.getByRole('status', { name: 'Loading' })).toBeInTheDocument();
  });
});
