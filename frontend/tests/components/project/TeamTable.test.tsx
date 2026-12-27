import { describe, it, expect, vi } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { TeamTable } from '@/components/project';
import { createMember, createProjectInvitation } from '@tests/factories/project';
import { setLanguage, setTimeZone } from '@tests/support/reader-settings';

const baseProps = {
  isAdmin: true,
  currentUserId: 'user-1',
  onRemove: vi.fn(),
  onTransfer: vi.fn(),
  onMemberClick: vi.fn(),
};

describe('TeamTable - Rendering', () => {
  it('displays member avatar initials in team table', () => {
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    expect(screen.getByText('JD')).toBeInTheDocument();
  });

  it('renders a member with a photo_url without crashing, falling back to initials', () => {
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert', photo_url: 'https://example.com/photo.jpg' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    // The AvatarImage only swaps in once the image finishes loading (never happens
    // in the test environment), so the initials fallback is what actually renders.
    expect(screen.getByText('JS')).toBeInTheDocument();
  });

  it('renders the joined date through the shared formatDate helper', () => {
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', joined_at: '2024-03-15T12:00:00Z' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    // Spelled-out month, not a bare numeric date (AUD-031): unambiguous
    // regardless of DD/MM vs MM/DD locale conventions.
    expect(screen.getByText('Mar 15, 2024')).toBeInTheDocument();
  });

  it.each([
    ['en', 'Jul 19, 2026'],
    ['cs', '19. 7. 2026'],
  ] as const)('shows the joined date of the reader\'s time zone in %s', async (language, shown) => {
    setTimeZone('Europe/Prague');
    await setLanguage(language);
    const members = [createMember({ joined_at: '2026-07-18T22:30:00.123456Z' })];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    expect(screen.getByText(shown)).toBeInTheDocument();
  });
});

describe('TeamTable - Pending Invitations', () => {
  it('displays pending invitations in team table', () => {
    const invitations = [
      createProjectInvitation({
        invitee_first_name: 'Sophie',
        invitee_last_name: 'Wagner',
        invitee_email: 'sophie@example.com',
      }),
    ];

    render(<TeamTable {...baseProps} members={[]} pendingInvitations={invitations} />);

    expect(screen.getByText('Invited')).toBeInTheDocument();
  });

  it('shows invitee name and email in team table', () => {
    const invitations = [
      createProjectInvitation({
        invitee_first_name: 'Michael',
        invitee_last_name: 'Brown',
        invitee_email: 'michael@example.com',
      }),
    ];

    render(<TeamTable {...baseProps} members={[]} pendingInvitations={invitations} />);

    expect(screen.getByText('Michael Brown')).toBeInTheDocument();
    expect(screen.getByText('michael@example.com')).toBeInTheDocument();
  });

  it('displays invitation when invitee has null last name', () => {
    const invitations = [
      createProjectInvitation({
        invitee_first_name: 'Cher',
        invitee_last_name: null,
        invitee_email: 'cher@example.com',
      }),
    ];

    render(<TeamTable {...baseProps} members={[]} pendingInvitations={invitations} />);

    expect(screen.getByText('Cher')).toBeInTheDocument();
  });

  it('draws an invitation row in the muted colour, with nothing faded', () => {
    const invitations = [
      createProjectInvitation({
        invitee_first_name: 'Sophie',
        invitee_last_name: 'Wagner',
        invitee_email: 'sophie@example.com',
      }),
    ];

    render(
      <TeamTable
        {...baseProps}
        members={[]}
        pendingInvitations={invitations}
        onRevokeInvitation={vi.fn()}
      />,
    );

    const row = screen.getByText('Sophie Wagner').closest('tr')!;
    // The button's own disabled state is a variant class, which fades nothing by itself.
    const faded = [row, ...row.querySelectorAll('*')].filter((element) =>
      [...element.classList].some((name) => name.startsWith('opacity-')),
    );
    expect(faded).toEqual([]);
    expect(screen.getByText('Sophie Wagner').closest('th')).toHaveClass('text-muted-foreground');
    expect(screen.getByText('sophie@example.com')).toHaveClass('text-muted-foreground');
    expect(screen.getByText('Invited')).toHaveClass('text-muted-foreground');
    expect(screen.getByText('Invited')).not.toHaveClass('text-foreground');
  });
});

describe('TeamTable - Revoke Invitation', () => {
  const invitation = createProjectInvitation({
    id: 'inv-7',
    invitee_first_name: 'Sophie',
    invitee_last_name: 'Wagner',
  });

  it('calls onRevokeInvitation with the invitation when the admin clicks revoke', async () => {
    const user = userEvent.setup();
    const onRevokeInvitation = vi.fn();

    render(
      <TeamTable
        {...baseProps}
        members={[]}
        pendingInvitations={[invitation]}
        onRevokeInvitation={onRevokeInvitation}
      />
    );

    await user.click(
      screen.getByRole('button', { name: 'Revoke the invitation for Sophie Wagner' })
    );

    expect(onRevokeInvitation).toHaveBeenCalledTimes(1);
    expect(onRevokeInvitation).toHaveBeenCalledWith(invitation);
  });

  it('shows no revoke button to a non-admin', () => {
    render(
      <TeamTable
        {...baseProps}
        isAdmin={false}
        members={[]}
        pendingInvitations={[invitation]}
        onRevokeInvitation={vi.fn()}
      />
    );

    expect(screen.queryByRole('button', { name: /revoke the invitation/i })).not.toBeInTheDocument();
  });

  it('shows no revoke button when no handler is given', () => {
    render(<TeamTable {...baseProps} members={[]} pendingInvitations={[invitation]} />);

    expect(screen.queryByRole('button', { name: /revoke the invitation/i })).not.toBeInTheDocument();
  });
});

describe('TeamTable - Row Semantics', () => {
  const members = [
    createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
  ];

  it('keeps rows as plain rows, not buttons', () => {
    const { container } = render(
      <TeamTable
        {...baseProps}
        members={members}
        pendingInvitations={[createProjectInvitation()]}
      />
    );

    // header row + member row + invitation row, all still exposed as rows
    expect(screen.getAllByRole('row')).toHaveLength(3);
    for (const row of container.querySelectorAll('tr')) {
      expect(row).not.toHaveAttribute('role');
      expect(row).not.toHaveAttribute('tabindex');
      expect(row).not.toHaveAttribute('aria-label');
    }
  });

  it('heads each row with the name of the person alone', () => {
    render(
      <TeamTable
        {...baseProps}
        members={members}
        pendingInvitations={[createProjectInvitation({ invitee_first_name: 'Sophie', invitee_last_name: 'Wagner' })]}
      />
    );

    expect(screen.getAllByRole('rowheader').map((header) => header.textContent)).toEqual([
      expect.stringMatching(/^JS\s*Jane Smith$/),
      expect.stringMatching(/^SW\s*Sophie Wagner$/),
    ]);
    expect(screen.getByRole('rowheader', { name: 'Jane Smith' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Sophie Wagner' })).toBeInTheDocument();
  });

  it.each([
    ['en', 'View profile'],
    ['cs', 'Zobrazit profil'],
  ] as const)('describes what the name button does, in %s', async (language, description) => {
    await setLanguage(language);
    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    expect(screen.getByRole('button', { name: 'Jane Smith' })).toHaveAccessibleDescription(description);
    expect(screen.getByText(description)).not.toBeVisible();
  });

  it('gives the actions column header an accessible name', () => {
    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    expect(screen.getByRole('columnheader', { name: 'Actions' })).toBeInTheDocument();
  });

  it('renders no actions column header for a non-admin', () => {
    render(<TeamTable {...baseProps} isAdmin={false} members={members} pendingInvitations={[]} />);

    expect(screen.queryByRole('columnheader', { name: 'Actions' })).not.toBeInTheDocument();
  });

  it('marks the selected member control with aria-current', () => {
    render(
      <TeamTable
        {...baseProps}
        members={members}
        pendingInvitations={[]}
        selectedMemberId="user-2"
      />
    );

    expect(screen.getByRole('button', { name: 'Jane Smith' })).toHaveAttribute(
      'aria-current',
      'true'
    );
  });
});

describe('TeamTable - Member Row Interaction', () => {
  it('calls onMemberClick once when the member control is clicked', async () => {
    const user = userEvent.setup();
    const onMemberClick = vi.fn();
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} onMemberClick={onMemberClick} />);

    await user.click(screen.getByRole('button', { name: 'Jane Smith' }));

    expect(onMemberClick).toHaveBeenCalledTimes(1);
    expect(onMemberClick).toHaveBeenCalledWith(members[0]);
  });

  it('keeps the row click as a mouse convenience', async () => {
    const user = userEvent.setup();
    const onMemberClick = vi.fn();
    const members = [
      createMember({
        user_id: 'user-2',
        first_name: 'Jane',
        last_name: 'Smith',
        email: 'jane.smith@example.com',
        role: 'expert',
      }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} onMemberClick={onMemberClick} />);

    await user.click(screen.getByText('jane.smith@example.com'));

    expect(onMemberClick).toHaveBeenCalledTimes(1);
    expect(onMemberClick).toHaveBeenCalledWith(members[0]);
  });

  it('reaches the member control with Tab and opens it with Enter', async () => {
    const user = userEvent.setup();
    const onMemberClick = vi.fn();
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} onMemberClick={onMemberClick} />);

    await user.tab();
    expect(screen.getByRole('button', { name: 'Jane Smith' })).toHaveFocus();

    await user.keyboard('{Enter}');

    expect(onMemberClick).toHaveBeenCalledTimes(1);
    expect(onMemberClick).toHaveBeenCalledWith(members[0]);
  });

  it('opens the member control with Space', async () => {
    const user = userEvent.setup();
    const onMemberClick = vi.fn();
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} onMemberClick={onMemberClick} />);

    await user.tab();
    await user.keyboard(' ');

    expect(onMemberClick).toHaveBeenCalledTimes(1);
    expect(onMemberClick).toHaveBeenCalledWith(members[0]);
  });

  it('puts the member control first in the tab order, before the row actions', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];

    render(<TeamTable {...baseProps} members={members} pendingInvitations={[]} />);

    await user.tab();
    expect(screen.getByRole('button', { name: 'Jane Smith' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: /make jane smith the organizer/i })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: /remove jane smith from team/i })).toHaveFocus();
  });

  it('does not call onMemberClick when the remove button is clicked, and calls onRemove instead', async () => {
    const user = userEvent.setup();
    const onMemberClick = vi.fn();
    const onRemove = vi.fn();
    const members = [
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];

    render(
      <TeamTable
        {...baseProps}
        members={members}
        pendingInvitations={[]}
        onMemberClick={onMemberClick}
        onRemove={onRemove}
      />
    );

    await user.click(screen.getByRole('button', { name: /remove jane smith from team/i }));

    expect(onRemove).toHaveBeenCalledWith(members[0]);
    expect(onMemberClick).not.toHaveBeenCalled();
  });
});

describe('TeamTable - E-mail column', () => {
  const members = [
    createMember({ user_id: 'user-1', first_name: 'John', role: 'admin', email: 'john@example.com' }),
    createMember({ user_id: 'user-2', first_name: 'Jane', role: 'expert', email: 'jane@example.com' }),
  ];
  const invitations = [createProjectInvitation({ invitee_email: 'sophie@example.com' })];

  it('shows the e-mail header and every address to the admin', () => {
    render(<TeamTable {...baseProps} members={members} pendingInvitations={invitations} />);

    expect(screen.getByRole('columnheader', { name: 'Email' })).toBeInTheDocument();
    expect(screen.getByText('john@example.com')).toBeInTheDocument();
    expect(screen.getByText('jane@example.com')).toBeInTheDocument();
    expect(screen.getByText('sophie@example.com')).toBeInTheDocument();
  });

  it('renders no e-mail header or address for a non-admin', () => {
    // The API sends null for other members; the column must not render at all.
    const hidden = members.map((member) => ({ ...member, email: null }));

    render(<TeamTable {...baseProps} isAdmin={false} members={hidden} pendingInvitations={[]} />);

    expect(screen.queryByRole('columnheader', { name: 'Email' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('columnheader')).toHaveLength(3);
    for (const row of screen.getAllByRole('row').slice(1)) {
      expect(row.querySelectorAll('th, td')).toHaveLength(3);
    }
  });

  it('hides an address from a non-admin even when one is present', () => {
    render(<TeamTable {...baseProps} isAdmin={false} members={members} pendingInvitations={[]} />);

    expect(screen.queryByText('john@example.com')).not.toBeInTheDocument();
    expect(screen.queryByText('jane@example.com')).not.toBeInTheDocument();
  });

  it('hides the invitee address and its cell from a non-admin', () => {
    render(
      <TeamTable {...baseProps} isAdmin={false} members={members} pendingInvitations={invitations} />,
    );

    expect(screen.queryByText('sophie@example.com')).not.toBeInTheDocument();
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows).toHaveLength(members.length + invitations.length);
    const invitationRow = rows[rows.length - 1];
    expect(invitationRow.querySelectorAll('td')).toHaveLength(
      rows[0].querySelectorAll('td').length,
    );
  });
});
