import { useState } from 'react';
import { describe, it, expect, vi } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { MemberProfileDialog } from '@/components/project';
import { createMember, createOpinion } from '@tests/factories/project';
import { setLanguage, setTimeZone } from '@tests/support/reader-settings';
import type { Member } from '@/types/api';

describe('MemberProfileDialog - No Member', () => {
  it('renders nothing when member is null', () => {
    render(<MemberProfileDialog member={null} opinion={null} onOpenChange={vi.fn()} />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('MemberProfileDialog - Basic Rendering', () => {
  it('renders the member name as the dialog heading', () => {
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Jane Smith' })).toBeInTheDocument();
  });

  it('displays role badge in profile dialog', () => {
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Expert')).toBeInTheDocument();
  });

  it('shows admin badge variant in profile dialog for admin member', () => {
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'admin' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Organizer')).toBeInTheDocument();
  });

  it('handles member with null last_name', () => {
    const member = createMember({ first_name: 'Madonna', last_name: null, role: 'expert' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    expect(screen.getByRole('heading', { name: 'Madonna' })).toBeInTheDocument();
  });

  it('renders without crashing for a member with a photo_url', () => {
    const member = createMember({
      first_name: 'Jane',
      last_name: 'Smith',
      role: 'expert',
      photo_url: 'https://example.com/photo.jpg',
    });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    expect(screen.getByRole('heading', { name: 'Jane Smith' })).toBeInTheDocument();
  });

  it('renders the joined date through the shared formatDate helper', () => {
    const member = createMember({
      first_name: 'Jane',
      last_name: 'Smith',
      role: 'expert',
      joined_at: '2024-03-15T12:00:00Z',
    });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    // Spelled-out month, not a bare numeric date (AUD-031): unambiguous
    // regardless of DD/MM vs MM/DD locale conventions.
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Mar 15, 2024')).toBeInTheDocument();
  });

  it.each([
    ['en', 'Jul 19, 2026'],
    ['cs', '19. 7. 2026'],
  ] as const)('shows the joined date of the reader\'s time zone in %s', async (language, shown) => {
    setTimeZone('Europe/Prague');
    await setLanguage(language);
    const member = createMember({ joined_at: '2026-07-18T22:30:00.123456Z' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    expect(within(screen.getByRole('dialog')).getByText(shown)).toBeInTheDocument();
  });
});

describe('MemberProfileDialog - Opinion Content', () => {
  it('displays the position of the expert', () => {
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });
    const opinion = createOpinion({
      user_id: member.user_id,
      position: 'Head of Research',
      lower_bound: 10,
      peak: 20,
      upper_bound: 30,
      centroid: 20,
    });

    render(<MemberProfileDialog member={member} opinion={opinion} onOpenChange={vi.fn()} />);

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Head of Research')).toBeInTheDocument();
  });

  it('shows the opinion as a named table with a row for every value', () => {
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });
    const opinion = createOpinion({
      user_id: member.user_id,
      lower_bound: 10,
      peak: 20,
      upper_bound: 36,
      centroid: 22,
    });

    render(<MemberProfileDialog member={member} opinion={opinion} onOpenChange={vi.fn()} />);

    const table = screen.getByRole('table', { name: 'Opinion' });
    const rows = within(table).getAllByRole('row').map((row) => [
      within(row).getByRole('rowheader').textContent,
      within(row).getByRole('cell').textContent,
    ]);
    expect(rows).toEqual([
      ['Lowest', '10.00'],
      ['Best guess', '20.00'],
      ['Highest', '36.00'],
      ['Centroid', '22.00'],
    ]);
  });

  it('shows no opinion message when member has no opinion', () => {
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={vi.fn()} />);

    expect(screen.getByText('No opinion submitted yet')).toBeInTheDocument();
  });
});

describe('MemberProfileDialog - Closing', () => {
  function Harness({ initialMember }: { initialMember: Member | null }) {
    const [member, setMember] = useState(initialMember);
    return (
      <MemberProfileDialog
        member={member}
        opinion={null}
        onOpenChange={(open) => !open && setMember(null)}
      />
    );
  }

  it('closes the dialog when dismissed', async () => {
    const user = userEvent.setup();
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });

    render(<Harness initialMember={member} />);

    expect(screen.getByRole('dialog')).toBeInTheDocument();

    await user.keyboard('{Escape}');

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('calls onOpenChange(false) when dismissed', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const member = createMember({ first_name: 'Jane', last_name: 'Smith', role: 'expert' });

    render(<MemberProfileDialog member={member} opinion={null} onOpenChange={onOpenChange} />);

    await user.keyboard('{Escape}');

    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});
