import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import Profile from '@/pages/Profile';
import { ProtectedRoute } from '@/components/auth/ProtectedRoute';
import { AuthProvider } from '@/contexts/AuthContext';
import { api } from '@/lib/api';
import { User } from '@/types/api';
import { createUser } from '@tests/factories/user';
import { deferred } from '@tests/support/deferred';

vi.mock('@/lib/api', () => ({
  api: {
    getCurrentUser: vi.fn(),
    updateCurrentUser: vi.fn(),
    uploadPhoto: vi.fn(),
    deletePhoto: vi.fn(),
    setOnSessionExpired: vi.fn(),
    sessionChanged: vi.fn(),
  },
}));

const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

vi.mock('framer-motion', () => framerMotionMock);

type UserSession = ReturnType<typeof userEvent.setup>;

// A browser drops the focus of a button that turns disabled, happy-dom does not, so a
// disabled state that comes and goes between two assertions is recorded as it happens.
function recordDisabling(button: HTMLElement) {
  const records: MutationRecord[] = [];
  const observer = new MutationObserver((batch) => records.push(...batch));
  observer.observe(button, { attributes: true, attributeFilter: ['disabled'] });
  return () => [...records, ...observer.takeRecords()];
}

// The page behind the real session, with a password already typed into the other form.
async function openProfile(user: UserSession, signedIn: User) {
  vi.mocked(api.getCurrentUser).mockResolvedValue(signedIn);
  render(
    <AuthProvider>
      <ProtectedRoute>
        <Profile />
      </ProtectedRoute>
    </AuthProvider>
  );
  await user.type(await screen.findByLabelText('Current Password'), 'Secret123!');
  return screen.getByRole('main');
}

const expectSamePage = (main: HTMLElement) => {
  expect(screen.getByRole('main')).toBe(main);
  expect(screen.getByLabelText('Current Password')).toHaveValue('Secret123!');
  expect(api.getCurrentUser).toHaveBeenCalledTimes(1);
};

const choosePhoto = () =>
  fireEvent.change(screen.getByLabelText('Profile photo'), {
    target: { files: [new File(['photo-data'], 'avatar.png', { type: 'image/png' })] },
  });

const signedInUser = (overrides: Partial<User> = {}) =>
  createUser({ first_name: 'John', last_name: 'Doe', ...overrides });

describe('Profile - a write leaves the page standing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('saves the name without rebuilding the page', async () => {
    const user = userEvent.setup();
    const signedIn = signedInUser();
    const answer = deferred<User>();
    vi.mocked(api.updateCurrentUser).mockReturnValueOnce(answer.promise);
    const main = await openProfile(user, signedIn);
    await user.clear(screen.getByLabelText('First Name *'));
    await user.type(screen.getByLabelText('First Name *'), 'Jane');
    const save = screen.getByRole('button', { name: 'Save Changes' });
    await waitFor(() => expect(save).toBeEnabled());
    const disablings = recordDisabling(save);

    save.focus();
    await user.keyboard('{Enter}');
    expect(save).toHaveFocus();
    expect(save).toBeEnabled();
    await act(async () => answer.resolve({ ...signedIn, first_name: 'Jane' }));

    expect(await screen.findByRole('heading', { name: 'Jane Doe' })).toBeInTheDocument();
    await waitFor(() => expect(save).toHaveTextContent('Save Changes'));
    expect(save).toHaveFocus();
    expect(save).toBeEnabled();
    expect(disablings()).toHaveLength(0);
    expectSamePage(main);
  });

  it('shows the names of another account when a check finds it after a save', async () => {
    const user = userEvent.setup();
    const signedIn = signedInUser();
    vi.mocked(api.updateCurrentUser).mockResolvedValueOnce({ ...signedIn, first_name: 'Jane' });
    await openProfile(user, signedIn);
    await user.clear(screen.getByLabelText('First Name *'));
    await user.type(screen.getByLabelText('First Name *'), 'Jane');
    await user.click(screen.getByRole('button', { name: 'Save Changes' }));
    await screen.findByRole('heading', { name: 'Jane Doe' });
    vi.mocked(api.getCurrentUser).mockResolvedValue(
      createUser({ id: 'another-account', first_name: 'Bob', last_name: 'Bee' })
    );
    const checkSession = vi.mocked(api.setOnSessionExpired).mock.lastCall?.[0];

    await act(async () => checkSession?.());

    expect(await screen.findByRole('heading', { name: 'Bob Bee' })).toBeInTheDocument();
    expect(screen.getByLabelText('First Name *')).toHaveValue('Bob');
    expect(screen.getByLabelText('Last Name')).toHaveValue('Bee');
    expect(screen.getByLabelText('Current Password')).toHaveValue('');
  });

  it('keeps what is typed into a field while the save is out', async () => {
    const user = userEvent.setup();
    const signedIn = signedInUser();
    const answer = deferred<User>();
    vi.mocked(api.updateCurrentUser).mockReturnValueOnce(answer.promise);
    await openProfile(user, signedIn);
    await user.clear(screen.getByLabelText('First Name *'));
    await user.type(screen.getByLabelText('First Name *'), 'Jane');
    await user.click(screen.getByRole('button', { name: 'Save Changes' }));
    await user.type(screen.getByLabelText('Last Name'), '-Smith');

    await act(async () => answer.resolve({ ...signedIn, first_name: 'Janet' }));

    expect(await screen.findByRole('heading', { name: 'Janet Doe' })).toBeInTheDocument();
    expect(screen.getByLabelText('First Name *')).toHaveValue('Janet');
    expect(screen.getByLabelText('Last Name')).toHaveValue('Doe-Smith');
  });

  it('uploads a photo without rebuilding the page', async () => {
    const user = userEvent.setup();
    const signedIn = signedInUser();
    const answer = deferred<User>();
    vi.mocked(api.uploadPhoto).mockReturnValueOnce(answer.promise);
    const main = await openProfile(user, signedIn);
    const chooser = vi.spyOn(screen.getByLabelText<HTMLInputElement>('Profile photo'), 'click');
    const upload = screen.getByRole('button', { name: 'Upload photo' });
    const disablings = recordDisabling(upload);

    upload.focus();
    await user.keyboard('{Enter}');
    choosePhoto();
    expect(upload).toHaveAttribute('aria-disabled', 'true');
    expect(upload).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(chooser).toHaveBeenCalledTimes(1);
    await act(async () =>
      answer.resolve({ ...signedIn, photo_url: 'https://example.com/new.jpg' })
    );

    expect(screen.getByRole('button', { name: 'Delete photo' })).toBeInTheDocument();
    expect(mockToast).toHaveBeenCalledWith({ title: 'Profile photo updated' });
    expect(upload).not.toHaveAttribute('aria-disabled');
    expect(upload).toHaveFocus();
    expect(disablings()).toHaveLength(0);
    expectSamePage(main);
  });

  it('does not ask to delete the photo while another is on its way', async () => {
    const user = userEvent.setup();
    const signedIn = signedInUser({ photo_url: 'https://example.com/old.jpg' });
    const answer = deferred<User>();
    vi.mocked(api.uploadPhoto).mockReturnValueOnce(answer.promise);
    await openProfile(user, signedIn);
    choosePhoto();
    const opener = screen.getByRole('button', { name: 'Delete photo' });

    opener.focus();
    await user.keyboard('{Enter}');
    expect(opener).toHaveAttribute('aria-disabled', 'true');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await act(async () =>
      answer.resolve({ ...signedIn, photo_url: 'https://example.com/new.jpg' })
    );

    expect(opener).not.toHaveAttribute('aria-disabled');
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
  });

  it.each(['the name', 'the deletion'])(
    'keeps a new name and a deleted photo when %s is answered first',
    async (first) => {
      const user = userEvent.setup();
      const signedIn = signedInUser({ photo_url: 'https://example.com/old.jpg' });
      const saved = deferred<User>();
      const deleted = deferred<void>();
      vi.mocked(api.updateCurrentUser).mockReturnValueOnce(saved.promise);
      vi.mocked(api.deletePhoto).mockReturnValueOnce(deleted.promise);
      await openProfile(user, signedIn);
      await user.clear(screen.getByLabelText('First Name *'));
      await user.type(screen.getByLabelText('First Name *'), 'Jane');
      await user.click(screen.getByRole('button', { name: 'Save Changes' }));
      await user.click(screen.getByRole('button', { name: 'Delete photo' }));
      await user.click(await screen.findByRole('button', { name: 'Delete' }));

      // The name was written while the photo was still there, so its answer names it.
      const answers = [
        () => saved.resolve({ ...signedIn, first_name: 'Jane' }),
        () => deleted.resolve(),
      ];
      if (first === 'the deletion') answers.reverse();
      for (const answer of answers) await act(async () => answer());

      expect(await screen.findByRole('heading', { name: 'Jane Doe' })).toBeInTheDocument();
      expect(screen.getByLabelText('First Name *')).toHaveValue('Jane');
      expect(screen.queryByRole('button', { name: 'Delete photo' })).not.toBeInTheDocument();
    }
  );
});
