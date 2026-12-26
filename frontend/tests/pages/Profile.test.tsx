import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import i18n from '@/i18n';
import Profile from '@/pages/Profile';
import { createUser } from '@tests/factories/user';
import { deferred } from '@tests/support/deferred';
import { listenToTheFocus } from '@tests/support/focus';
import { HttpError, RateLimitError, ServerError } from '@/lib/errors';

// Mock useNavigate
const mockNavigate = vi.fn();
vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Mock api
const mockApi = {
  updateCurrentUser: vi.fn(),
  changePassword: vi.fn(),
  deleteAccount: vi.fn(),
  getProjects: vi.fn(),
  getMembers: vi.fn(),
  uploadPhoto: vi.fn(),
  deletePhoto: vi.fn(),
  exportData: vi.fn(),
};
vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>();
  return {
    ...actual,
    api: {
      updateCurrentUser: (data: unknown) => mockApi.updateCurrentUser(data),
      changePassword: (data: unknown) => mockApi.changePassword(data),
      deleteAccount: (password: string, dispositions: unknown) =>
        mockApi.deleteAccount(password, dispositions),
      getProjects: () => mockApi.getProjects(),
      getMembers: (projectId: string) => mockApi.getMembers(projectId),
      uploadPhoto: (file: File) => mockApi.uploadPhoto(file),
      deletePhoto: () => mockApi.deletePhoto(),
      exportData: () => mockApi.exportData(),
    },
  };
});

// Mock the file-download helper so no real Blob/anchor is exercised here
const mockDownloadJson = vi.fn();
vi.mock('@/lib/download', () => ({
  downloadJson: (data: unknown, filename: string) => mockDownloadJson(data, filename),
}));

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

// Mock useAuth
const mockUser = createUser({ first_name: 'John', last_name: 'Doe', email: 'john@example.com' });
const mockRefreshUser = vi.fn();
const mockLogout = vi.fn();
const mockSetCurrentUser = vi.fn();

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    user: mockUser,
    isLoading: false,
    isAuthenticated: true,
    refreshUser: mockRefreshUser,
    setCurrentUser: mockSetCurrentUser,
    logout: mockLogout,
  }),
}));

vi.mock('framer-motion', () => framerMotionMock);

describe('Profile', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders user name and email', () => {
    render(<Profile />);

    expect(screen.getByText('John Doe')).toBeInTheDocument();
    expect(screen.getByText('john@example.com')).toBeInTheDocument();
  });

  it('does not show the assistant privacy card in a build without the assistant', () => {
    render(<Profile />);

    expect(screen.getByText('Edit Profile')).toBeInTheDocument();
    expect(screen.queryByText('Assistant Privacy')).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });

  it('renders user initials in avatar', () => {
    render(<Profile />);

    expect(screen.getByText('JD')).toBeInTheDocument();
  });

  it('renders Edit Profile section', () => {
    render(<Profile />);

    expect(screen.getByText('Edit Profile')).toBeInTheDocument();
    expect(screen.getByLabelText('First Name *')).toBeInTheDocument();
    expect(screen.getByLabelText('Last Name')).toBeInTheDocument();
  });

  it('renders Change Password section', () => {
    render(<Profile />);

    expect(screen.getByText('Change Password')).toBeInTheDocument();
    expect(screen.getByLabelText('Current Password')).toBeInTheDocument();
    expect(screen.getByLabelText('New Password')).toBeInTheDocument();
    expect(screen.getByLabelText('Confirm New Password')).toBeInTheDocument();
  });

  it('renders Danger Zone section', () => {
    render(<Profile />);

    expect(screen.getByText('Danger Zone')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete Account' })).toBeInTheDocument();
  });

  it('pre-fills first name and last name inputs', () => {
    render(<Profile />);

    const firstNameInput = screen.getByLabelText('First Name *') as HTMLInputElement;
    const lastNameInput = screen.getByLabelText('Last Name') as HTMLInputElement;

    expect(firstNameInput.value).toBe('John');
    expect(lastNameInput.value).toBe('Doe');
  });
});

describe('Profile - Edit Profile', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('calls api.updateCurrentUser on save', async () => {
    const user = userEvent.setup();
    mockApi.updateCurrentUser.mockResolvedValueOnce({ ...mockUser, first_name: 'Jane' });

    render(<Profile />);

    const firstNameInput = screen.getByLabelText('First Name *');
    await user.clear(firstNameInput);
    await user.type(firstNameInput, 'Jane');

    await user.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => {
      expect(mockApi.updateCurrentUser).toHaveBeenCalledWith({
        first_name: 'Jane',
        last_name: 'Doe',
      });
    });
  });

  it('shows success toast on profile update', async () => {
    const user = userEvent.setup();
    mockApi.updateCurrentUser.mockResolvedValueOnce(mockUser);

    render(<Profile />);

    await user.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Profile updated' })
      );
    });
  });

  it('hands the saved user to the session and shows the names the server kept', async () => {
    const user = userEvent.setup();
    const saved = { ...mockUser, first_name: 'Jane', last_name: 'Novak' };
    mockApi.updateCurrentUser.mockResolvedValueOnce(saved);
    render(<Profile />);
    await user.clear(screen.getByLabelText('First Name *'));
    await user.type(screen.getByLabelText('First Name *'), 'jane');

    await user.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() => expect(screen.getByLabelText('First Name *')).toHaveValue('Jane'));
    expect(screen.getByLabelText('Last Name')).toHaveValue('Novak');
    expect(mockSetCurrentUser).toHaveBeenCalledExactlyOnceWith({
      id: saved.id,
      first_name: saved.first_name,
      last_name: saved.last_name,
    });
    expect(mockRefreshUser).not.toHaveBeenCalled();
  });

  it('shows error for invalid name format', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const firstNameInput = screen.getByLabelText('First Name *');
    await user.clear(firstNameInput);
    await user.type(firstNameInput, 'John123');
    await user.tab();

    expect(await screen.findByText(/can only contain letters/i)).toBeInTheDocument();
  });

});

describe('Profile - Change Password', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('calls api.changePassword with correct data', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockResolvedValueOnce({});

    render(<Profile />);

    await user.type(screen.getByLabelText('Current Password'), 'oldPassword123!');
    await user.type(screen.getByLabelText('New Password'), 'NewPassword1!@#');
    await user.type(screen.getByLabelText('Confirm New Password'), 'NewPassword1!@#');

    await user.click(screen.getByRole('button', { name: 'Update Password' }));

    await waitFor(() => {
      expect(mockApi.changePassword).toHaveBeenCalledWith({
        current_password: 'oldPassword123!',
        new_password: 'NewPassword1!@#',
      });
    });
  });

  it('shows an inline error when passwords do not match', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    await user.type(screen.getByLabelText('Current Password'), 'oldPassword123!');
    await user.type(screen.getByLabelText('New Password'), 'NewPassword1!@#');
    await user.type(screen.getByLabelText('Confirm New Password'), 'DiffPassword1!@#');
    await user.tab();

    // The mismatch is reported under the field, not as a toast, so it stays
    // next to the input the user has to correct.
    expect(await screen.findByText('Passwords must match')).toBeInTheDocument();
    expect(mockApi.changePassword).not.toHaveBeenCalled();
  });

  it('shows password requirements when typing new password', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    await user.type(screen.getByLabelText('New Password'), 'abc');

    expect(screen.getByText(/at least 12 characters/i)).toBeInTheDocument();
  });

  it('ties the password requirements to the new password field and says which are met', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const input = screen.getByLabelText('New Password');
    expect(input).toBeRequired();
    expect(screen.getByLabelText('Confirm New Password')).toBeRequired();
    expect(input).not.toHaveAttribute('aria-describedby');

    await user.type(input, 'Password');

    const checklist = document.getElementById(input.getAttribute('aria-describedby') ?? '');
    expect(checklist).toHaveTextContent('At least 12 characters not met');
    expect(checklist).toHaveTextContent('An uppercase letter (A-Z) met');

    await user.clear(input);
    await user.type(input, 'NewPassword1!@#');

    expect(input).not.toHaveAttribute('aria-describedby');
  });
});

describe('Profile - Photo Buttons a11y', () => {
  const originalPhotoUrl = mockUser.photo_url;

  beforeEach(() => {
    vi.clearAllMocks();
    mockUser.photo_url = null;
  });

  afterEach(() => {
    mockUser.photo_url = originalPhotoUrl;
  });

  it('upload photo button has aria-label', () => {
    render(<Profile />);

    expect(screen.getByRole('button', { name: /upload photo|nahrát fotku/i })).toBeInTheDocument();
  });

  it('delete photo button has aria-label when photo exists', () => {
    mockUser.photo_url = 'https://example.com/photo.jpg';
    render(<Profile />);

    expect(screen.getByRole('button', { name: /delete photo|smazat fotku/i })).toBeInTheDocument();
  });
});

describe('Profile - Delete Account', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getProjects.mockResolvedValue([]);
    mockApi.getMembers.mockResolvedValue([]);
  });

  it('opens delete confirmation modal', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    await user.click(screen.getByRole('button', { name: 'Delete Account' }));

    await waitFor(() => {
      expect(screen.getByText('Delete Account?')).toBeInTheDocument();
    });
  });

  it('gives focus back to Delete Account when the modal is closed by Escape', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    const opener = screen.getByRole('button', { name: 'Delete Account' });

    opener.focus();
    await user.keyboard('{Enter}');
    await screen.findByRole('alertdialog');
    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it('calls api.deleteAccount and navigates to home on confirm', async () => {
    const user = userEvent.setup();
    mockApi.deleteAccount.mockResolvedValueOnce(undefined);

    render(<Profile />);

    await user.click(screen.getByRole('button', { name: 'Delete Account' }));

    const dialog = await screen.findByRole('alertdialog');
    await user.type(await within(dialog).findByLabelText('Current Password'), 'my-password');
    const confirm = screen.getByRole('button', { name: 'Delete My Account' });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith('my-password', []);
      expect(mockLogout).toHaveBeenCalled();
      expect(mockNavigate).toHaveBeenCalledWith('/');
    });
  });

  it('still navigates home and confirms deletion when the post-deletion sign-out fails', async () => {
    // The account is already gone by the time this runs, so a failed sign-out
    // request here has nothing left to protect, so it must not be mistaken for a
    // failed deletion or leave the dialog stuck open.
    const user = userEvent.setup();
    mockApi.deleteAccount.mockResolvedValueOnce(undefined);
    mockLogout.mockRejectedValueOnce(new Error('Network error'));

    render(<Profile />);

    await user.click(screen.getByRole('button', { name: 'Delete Account' }));

    const dialog = await screen.findByRole('alertdialog');
    await user.type(await within(dialog).findByLabelText('Current Password'), 'my-password');
    const confirm = screen.getByRole('button', { name: 'Delete My Account' });
    await waitFor(() => expect(confirm).toBeEnabled());
    await user.click(confirm);

    await waitFor(() => {
      expect(mockApi.deleteAccount).toHaveBeenCalledWith('my-password', []);
      expect(mockLogout).toHaveBeenCalled();
      expect(mockNavigate).toHaveBeenCalledWith('/');
      expect(mockToast).toHaveBeenCalledWith({ title: 'Account deleted' });
    });
    expect(screen.queryByText('Account deletion failed. Please try again.')).not.toBeInTheDocument();
  });
});

describe('Profile - Photo Upload', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows error toast when file exceeds 5 MB', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const fileInput = screen.getByLabelText('Profile photo') as HTMLInputElement;
    const oversizedFile = new File(['x'.repeat(6 * 1024 * 1024)], 'big.png', { type: 'image/png' });
    Object.defineProperty(oversizedFile, 'size', { value: 6 * 1024 * 1024 });

    await user.upload(fileInput, oversizedFile);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'File too large. Maximum size is 5 MB',
          variant: 'destructive',
        })
      );
    });
    expect(mockApi.uploadPhoto).not.toHaveBeenCalled();
  });

  it('uploads photo successfully and shows success toast', async () => {
    const user = userEvent.setup();
    const saved = { ...mockUser, photo_url: 'https://example.com/new.jpg' };
    mockApi.uploadPhoto.mockResolvedValueOnce(saved);

    render(<Profile />);

    const fileInput = screen.getByLabelText('Profile photo') as HTMLInputElement;
    const validFile = new File(['photo-data'], 'avatar.png', { type: 'image/png' });

    await user.upload(fileInput, validFile);

    await waitFor(() => {
      expect(mockApi.uploadPhoto).toHaveBeenCalledWith(validFile);
      expect(mockSetCurrentUser).toHaveBeenCalledExactlyOnceWith({
        id: saved.id,
        photo_url: saved.photo_url,
      });
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Profile photo updated' })
      );
    });
    expect(mockRefreshUser).not.toHaveBeenCalled();
  });

  it('shows error toast when upload API fails with Error', async () => {
    const user = userEvent.setup();
    mockApi.uploadPhoto.mockRejectedValueOnce(new Error('Upload failed'));

    render(<Profile />);

    const fileInput = screen.getByLabelText('Profile photo') as HTMLInputElement;
    const validFile = new File(['data'], 'pic.png', { type: 'image/png' });

    await user.upload(fileInput, validFile);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Upload failed',
          variant: 'destructive',
        })
      );
    });
  });

  it('shows the Czech text, not the English API detail, when the image has too many pixels', async () => {
    const user = userEvent.setup();
    mockApi.uploadPhoto.mockRejectedValueOnce(
      new HttpError('Image dimensions too large', 400, 'photo_dimensions_too_large')
    );

    render(<Profile />);
    const fileInput = screen.getByLabelText('Profile photo') as HTMLInputElement;
    await act(async () => {
      await i18n.changeLanguage('cs');
    });

    try {
      await user.upload(fileInput, new File(['data'], 'pic.png', { type: 'image/png' }));

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            description:
              'Obrázek je příliš velký. Každá strana smí mít nejvýš 8192 pixelů a celý obrázek zhruba 16 megapixelů (například 4096 × 4096).',
            variant: 'destructive',
          })
        );
      });
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it('shows fallback error toast when upload throws non-Error', async () => {
    const user = userEvent.setup();
    mockApi.uploadPhoto.mockRejectedValueOnce('unknown');

    render(<Profile />);

    const fileInput = screen.getByLabelText('Profile photo') as HTMLInputElement;
    const validFile = new File(['data'], 'pic.png', { type: 'image/png' });

    await user.upload(fileInput, validFile);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to upload photo',
          variant: 'destructive',
        })
      );
    });
  });

  it('triggers file input click when upload button is clicked', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const fileInput = screen.getByLabelText('Profile photo') as HTMLInputElement;
    const clickSpy = vi.spyOn(fileInput, 'click');

    await user.click(screen.getByRole('button', { name: /upload photo/i }));

    expect(clickSpy).toHaveBeenCalled();
    clickSpy.mockRestore();
  });
});

describe('Profile - Photo Delete', () => {
  const originalPhotoUrl = mockUser.photo_url;

  beforeEach(() => {
    vi.clearAllMocks();
    mockUser.photo_url = 'https://example.com/photo.jpg';
    mockApi.deletePhoto.mockResolvedValue(undefined);
    // The page reads the user anew when it renders next, as it does from the context.
    mockSetCurrentUser.mockImplementation((next: typeof mockUser) => {
      mockUser.photo_url = next.photo_url;
    });
  });

  afterEach(() => {
    mockUser.photo_url = originalPhotoUrl;
    mockSetCurrentUser.mockReset();
  });

  const press = async (user: ReturnType<typeof userEvent.setup>, button: HTMLElement) => {
    button.focus();
    await user.keyboard('{Enter}');
  };

  const askToDelete = async (user: ReturnType<typeof userEvent.setup>) => {
    const opener = screen.getByRole('button', { name: 'Delete photo' });
    await press(user, opener);
    return { opener, question: await screen.findByRole('alertdialog') };
  };

  it('asks before deleting anything', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const { question } = await askToDelete(user);

    expect(question).toHaveAccessibleName('Delete your photo?');
    expect(question).toHaveAccessibleDescription(
      'Your initials will be shown instead. You can upload another photo at any time. This action cannot be undone.',
    );
    expect(mockApi.deletePhoto).not.toHaveBeenCalled();
  });

  it.each([
    ['Escape', (user: ReturnType<typeof userEvent.setup>) => user.keyboard('{Escape}')],
    [
      'Cancel',
      (user: ReturnType<typeof userEvent.setup>) =>
        press(user, screen.getByRole('button', { name: /cancel/i })),
    ],
  ])('deletes nothing on %s and gives the focus back to the button', async (_case, close) => {
    const user = userEvent.setup();
    render(<Profile />);
    const { opener } = await askToDelete(user);

    await close(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
    expect(mockApi.deletePhoto).not.toHaveBeenCalled();
  });

  it('deletes the photo once confirmed and moves the focus to the upload button', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    await askToDelete(user);

    await press(user, screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Upload photo' })).toHaveFocus(),
    );
    expect(screen.queryByRole('button', { name: 'Delete photo' })).not.toBeInTheDocument();
    expect(mockApi.deletePhoto).toHaveBeenCalledTimes(1);
    expect(mockSetCurrentUser).toHaveBeenCalledExactlyOnceWith({ id: mockUser.id, photo_url: null });
    // Its loading status would swap the whole page for a loader.
    expect(mockRefreshUser).not.toHaveBeenCalled();
    expect(mockToast).toHaveBeenCalledWith({ title: 'Profile photo removed' });
  });

  it('keeps a password typed into the other form', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    await user.type(screen.getByLabelText('Current Password'), 'Secret123!');
    await askToDelete(user);

    await press(user, screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(screen.getByLabelText('Current Password')).toHaveValue('Secret123!');
  });

  it('keeps the question open and says why when the deletion is refused', async () => {
    const user = userEvent.setup();
    mockApi.deletePhoto.mockRejectedValue(new Error('Delete failed'));
    render(<Profile />);
    await askToDelete(user);

    await press(user, screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to remove photo',
          variant: 'destructive',
        })
      );
    });
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName('Delete your photo?');
    expect(mockSetCurrentUser).not.toHaveBeenCalled();
  });
});

describe('Profile - Name Validation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows error for invalid first name then clears on valid input', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const firstNameInput = screen.getByLabelText('First Name *');
    await user.clear(firstNameInput);
    await user.type(firstNameInput, 'John123');
    // Validation runs onTouched, so the field has to be blurred once before
    // errors appear; after that it revalidates as the user types.
    await user.tab();

    expect(await screen.findByText(/can only contain letters/i)).toBeInTheDocument();
    expect(firstNameInput).toHaveAttribute('aria-invalid', 'true');

    await user.clear(firstNameInput);
    await user.type(firstNameInput, 'John');

    await waitFor(() => {
      expect(screen.queryByText(/can only contain letters/i)).not.toBeInTheDocument();
    });
    expect(firstNameInput).toHaveAttribute('aria-invalid', 'false');
  });

  it('shows error for invalid last name then clears on valid input', async () => {
    const user = userEvent.setup();
    render(<Profile />);

    const lastNameInput = screen.getByLabelText('Last Name');
    await user.clear(lastNameInput);
    await user.type(lastNameInput, 'Doe@!');
    await user.tab();

    // Assert on this field's own message: tabbing lands in the password form
    // below, which touches its first field and raises an unrelated alert.
    const error = await screen.findByText(/can only contain letters/i);
    expect(error.closest('p')).toHaveAttribute('role', 'alert');
    expect(lastNameInput).toHaveAttribute('aria-invalid', 'true');

    await user.clear(lastNameInput);
    await user.type(lastNameInput, 'Doe');

    await waitFor(() => {
      expect(screen.queryByText(/can only contain letters/i)).not.toBeInTheDocument();
    });
    expect(lastNameInput).toHaveAttribute('aria-invalid', 'false');
  });

  // zod's own length text is English whatever the interface language, so a rule
  // without a message of its own shows it in the Czech interface too.
  it.each([
    ['en', 'First Name *', 'First name must be at most 100 characters'],
    ['cs', 'First Name *', 'Jméno může mít maximálně 100 znaků'],
    ['en', 'Last Name', 'Last name must be at most 100 characters'],
    ['cs', 'Last Name', 'Příjmení může mít maximálně 100 znaků'],
  ])(
    'shows the translated message in %s for the %s over the length limit',
    async (language, label, expected) => {
      const user = userEvent.setup();
      render(<Profile />);
      const input = screen.getByLabelText(label);
      await act(async () => {
        await i18n.changeLanguage(language);
      });

      try {
        await user.clear(input);
        await user.click(input);
        await user.paste('a'.repeat(101));
        await user.tab();

        expect(await screen.findByText(expected)).toBeInTheDocument();
        expect(screen.queryByText(/too big|expected string/i)).not.toBeInTheDocument();
      } finally {
        await act(async () => {
          await i18n.changeLanguage('en');
        });
      }
    }
  );
});

describe('Profile - Password Change Success/Error', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows success toast and clears fields on successful password change', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockResolvedValueOnce({});

    render(<Profile />);

    await user.type(screen.getByLabelText('Current Password'), 'OldPassword1!@#');
    await user.type(screen.getByLabelText('New Password'), 'NewPassword1!@#');
    await user.type(screen.getByLabelText('Confirm New Password'), 'NewPassword1!@#');

    await user.click(screen.getByRole('button', { name: 'Update Password' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Password updated' })
      );
    });

    // Fields should be cleared
    await waitFor(() => {
      expect((screen.getByLabelText('Current Password') as HTMLInputElement).value).toBe('');
      expect((screen.getByLabelText('New Password') as HTMLInputElement).value).toBe('');
      expect((screen.getByLabelText('Confirm New Password') as HTMLInputElement).value).toBe('');
    });
  });

  it('explains the sign-out and re-checks the session after a successful change', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockResolvedValueOnce({});

    render(<Profile />);

    await user.type(screen.getByLabelText('Current Password'), 'OldPassword1!@#');
    await user.type(screen.getByLabelText('New Password'), 'NewPassword1!@#');
    await user.type(screen.getByLabelText('Confirm New Password'), 'NewPassword1!@#');

    await user.click(screen.getByRole('button', { name: 'Update Password' }));

    // The change revokes every session, this one included, so the toast says so and
    // the session probe sends the user to sign in without a "Session expired" toast.
    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith({
        title: 'Password updated',
        description: expect.stringContaining('signed out'),
      });
    });
    expect(mockRefreshUser).toHaveBeenCalledTimes(1);
    expect(mockLogout).not.toHaveBeenCalled();
  });

  it('shows a wrong current password under its field, without a toast or a sign-out', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockRejectedValueOnce(
      new HttpError('Current password is incorrect', 400, 'current_password_incorrect')
    );

    render(<Profile />);

    await user.type(screen.getByLabelText('Current Password'), 'OldPassword1!@#');
    await user.type(screen.getByLabelText('New Password'), 'NewPassword1!@#');
    await user.type(screen.getByLabelText('Confirm New Password'), 'NewPassword1!@#');

    await user.click(screen.getByRole('button', { name: 'Update Password' }));

    expect(await screen.findByText('Current password is incorrect')).toBeInTheDocument();
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockRefreshUser).not.toHaveBeenCalled();
    expect(mockLogout).not.toHaveBeenCalled();
  });

});

describe('Profile - Data Export', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders Data Export section', () => {
    render(<Profile />);

    expect(screen.getByText('Download Your Data')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /download data/i })).toBeInTheDocument();
  });

  it('exports data and triggers a dated download with a success toast', async () => {
    const user = userEvent.setup();
    const payload = { profile: { email: 'john@example.com' } };
    mockApi.exportData.mockResolvedValueOnce(payload);

    render(<Profile />);

    await user.click(screen.getByRole('button', { name: /download data/i }));

    await waitFor(() => {
      expect(mockApi.exportData).toHaveBeenCalled();
      expect(mockDownloadJson).toHaveBeenCalledWith(
        payload,
        expect.stringMatching(/^become-data-export-\d{4}-\d{2}-\d{2}\.json$/)
      );
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Your data has been downloaded' })
      );
    });
  });

  it('keeps the focus while the data is on its way and asks for it once', async () => {
    const user = userEvent.setup();
    const answer = deferred<object>();
    mockApi.exportData.mockReturnValueOnce(answer.promise);
    render(<Profile />);
    const button = screen.getByRole('button', { name: /download data/i });

    button.focus();
    await user.keyboard('{Enter}');
    await user.keyboard('{Enter}');

    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toBeEnabled();
    expect(button).toHaveFocus();
    expect(mockApi.exportData).toHaveBeenCalledTimes(1);
    await act(async () => answer.resolve({}));
    expect(button).not.toHaveAttribute('aria-disabled');
    expect(button).toHaveFocus();
  });

  it('shows error toast and skips download when export fails with Error', async () => {
    const user = userEvent.setup();
    mockApi.exportData.mockRejectedValueOnce(new Error('Export boom'));

    render(<Profile />);

    await user.click(screen.getByRole('button', { name: /download data/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Export boom',
          variant: 'destructive',
        })
      );
    });
    expect(mockDownloadJson).not.toHaveBeenCalled();
  });

  it('shows fallback error toast when export throws non-Error', async () => {
    const user = userEvent.setup();
    mockApi.exportData.mockRejectedValueOnce('unknown');

    render(<Profile />);

    await user.click(screen.getByRole('button', { name: /download data/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to export your data',
          variant: 'destructive',
        })
      );
    });
  });
});

const STOPPED = (fields: string) => `This form can't be sent yet. Check the ${fields} marked above.`;

const getFirstName = () => screen.getByLabelText('First Name *');
const getSave = () => screen.getByRole('button', { name: 'Save Changes' });
const getUpdate = () => screen.getByRole('button', { name: 'Update Password' });

async function fillPasswords(
  user: ReturnType<typeof userEvent.setup>,
  [current, next, again]: string[] = ['OldPassword1!@#', 'NewPassword1!@#', 'NewPassword1!@#']
) {
  await user.type(screen.getByLabelText('Current Password'), current);
  await user.type(screen.getByLabelText('New Password'), next);
  await user.type(screen.getByLabelText('Confirm New Password'), again);
}

describe('Profile - a name sent wrongly', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('marks the first name as required, says what the star means and leaves the surname free', () => {
    render(<Profile />);

    expect(getFirstName()).toBeRequired();
    expect(screen.getByLabelText('Last Name')).not.toBeRequired();
    expect(screen.getByText('Fields marked * are required.')).toBeInTheDocument();
  });

  it('keeps the button on and shows the missing first name on a press', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    await user.clear(getFirstName());
    const heard = listenToTheFocus();

    expect(getSave()).toBeEnabled();
    await user.click(getSave());

    await waitFor(() => expect(getFirstName()).toHaveFocus());
    expect(heard[heard.length - 1]).toBe('First name is required');
    expect(screen.getByText(STOPPED('field'))).toBeInTheDocument();
    expect(mockApi.updateCurrentUser).not.toHaveBeenCalled();
  });

  it('counts both fields of a name with the wrong letters and sends nothing', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    await user.type(getFirstName(), '1');
    await user.type(screen.getByLabelText('Last Name'), '2');

    await user.click(getSave());

    expect(await screen.findByText(STOPPED('2 fields'))).toBeInTheDocument();
    expect(getFirstName()).toHaveFocus();
    expect(mockApi.updateCurrentUser).not.toHaveBeenCalled();
  });

  // Submitted through the form, not the button: the button ignores clicks while it is loading.
  it('sends one save when the form is submitted twice in a row', async () => {
    mockApi.updateCurrentUser.mockReturnValue(new Promise(() => {}));
    render(<Profile />);

    const form = getSave().closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockApi.updateCurrentUser).toHaveBeenCalled());
    expect(mockApi.updateCurrentUser).toHaveBeenCalledOnce();
  });

  it.each([
    ['an error with words of its own', new Error('Network error'), 'Network error'],
    ['a value that is no error', 'unknown', 'Failed to update profile'],
    ['a refusal of the API', new HttpError('Refused', 409), 'Failed to update profile'],
  ])('says %s above the button and keeps the name and the focus', async (_case, error, text) => {
    const user = userEvent.setup();
    mockApi.updateCurrentUser.mockRejectedValueOnce(error);
    render(<Profile />);
    await user.clear(getFirstName());
    await user.type(getFirstName(), 'Jane');

    getSave().focus();
    await user.keyboard('{Enter}');

    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    expect(getFirstName()).toHaveValue('Jane');
    expect(getSave()).toHaveFocus();
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockSetCurrentUser).not.toHaveBeenCalled();
  });

  it('drops a refusal of the name once the name is changed, and keeps an outage', async () => {
    const user = userEvent.setup();
    mockApi.updateCurrentUser
      .mockRejectedValueOnce(new HttpError('Refused', 409))
      .mockRejectedValueOnce(new ServerError());
    render(<Profile />);

    await user.click(getSave());
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await user.type(getFirstName(), 'a');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(getSave());
    const outage = await screen.findByRole('alert');
    await user.type(getFirstName(), 'a');
    expect(outage).toBeInTheDocument();
  });

  it('tells a failure that comes after the person left the page in a toast', async () => {
    const user = userEvent.setup();
    const answer = deferred<never>();
    mockApi.updateCurrentUser.mockReturnValueOnce(answer.promise);
    const { unmount } = render(<Profile />);
    await user.click(getSave());

    unmount();
    await act(async () => answer.reject(new ServerError()));

    expect(mockToast).toHaveBeenCalledExactlyOnceWith({
      description: 'The service is temporarily unavailable. Please try again in a moment.',
      variant: 'destructive',
    });
  });
});

describe('Profile - a password change sent wrongly', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('requires all three fields, with no star to explain', () => {
    render(<Profile />);

    for (const label of ['Current Password', 'New Password', 'Confirm New Password']) {
      expect(screen.getByLabelText(label)).toBeRequired();
    }
    // The one note on the page is the name's.
    expect(screen.getAllByText(/fields marked/i)).toHaveLength(1);
  });

  it('shows all three missing passwords on a press of the empty form and starts at the first', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    const heard = listenToTheFocus();

    expect(getUpdate()).toBeEnabled();
    await user.click(getUpdate());

    await waitFor(() => expect(screen.getByLabelText('Current Password')).toHaveFocus());
    expect(heard[heard.length - 1]).toBe('Password is required');
    expect(screen.getByText(STOPPED('3 fields'))).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mockApi.changePassword).not.toHaveBeenCalled();
  });

  it.each([
    ['a weak new password', ['old', 'weak', 'weak'], 'At least 12 characters'],
    [
      'two passwords that differ',
      ['OldPassword1!@#', 'NewPassword1!@#', 'DiffPassword1!@#'],
      'Passwords must match',
    ],
  ])('sends nothing for %s and says so at its field', async (_case, typed, message) => {
    const user = userEvent.setup();
    render(<Profile />);
    await fillPasswords(user, typed);

    await user.click(getUpdate());

    expect(await screen.findByText(STOPPED('field'))).toBeInTheDocument();
    expect(screen.getByText(message, { selector: 'p[id$="-error"] span' })).toBeInTheDocument();
    expect(mockApi.changePassword).not.toHaveBeenCalled();
  });

  it('sends one change when the form is submitted twice in a row', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockReturnValue(new Promise(() => {}));
    render(<Profile />);
    await fillPasswords(user);

    const form = getUpdate().closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockApi.changePassword).toHaveBeenCalled());
    expect(mockApi.changePassword).toHaveBeenCalledOnce();
  });

  it('judges the confirmation anew when the new password is repaired', async () => {
    const user = userEvent.setup();
    render(<Profile />);
    const next = screen.getByLabelText('New Password');
    const again = screen.getByLabelText('Confirm New Password');
    await user.type(screen.getByLabelText('Current Password'), 'OldPassword1!@#');
    await user.type(next, 'BrandNewPass456!x');
    await user.type(again, 'BrandNewPass456!');
    await user.type(next, '{Backspace}');
    await waitFor(() => expect(again).toHaveAttribute('aria-invalid', 'false'));
    await user.type(next, 'x');
    await user.click(getUpdate());
    const mismatch = await screen.findByText('Passwords must match');
    await user.type(next, 'y');
    expect(screen.getByText('Passwords must match')).toBe(mismatch);
    await user.type(next, '{Backspace}{Backspace}');
    await waitFor(() => expect(mismatch).not.toBeInTheDocument());
    expect(screen.queryByText(/can't be sent yet/)).not.toBeInTheDocument();
  });

  it('tells a wrong current password at its field alone', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockRejectedValueOnce(
      new HttpError('Current password is incorrect', 400, 'current_password_incorrect')
    );
    render(<Profile />);
    await fillPasswords(user);

    await user.click(getUpdate());

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Current password is incorrect');
    expect(screen.getByLabelText('Current Password')).toHaveAccessibleDescription(
      'Current password is incorrect'
    );
    expect(screen.queryByText(/this form can't be sent/i)).not.toBeInTheDocument();
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('says the wrong current password in the other language once the page is switched to it', async () => {
    const user = userEvent.setup();
    mockApi.changePassword.mockRejectedValueOnce(
      new HttpError('Refused', 400, 'current_password_incorrect')
    );
    render(<Profile />);
    await fillPasswords(user);
    await user.click(getUpdate());
    await screen.findByRole('alert');

    try {
      await act(async () => {
        await i18n.changeLanguage('cs');
      });

      expect(screen.getByRole('alert')).toHaveTextContent('Současné heslo není správné');
      expect(screen.getByRole('alert')).not.toHaveTextContent('Current password is incorrect');
    } finally {
      await act(async () => {
        await i18n.changeLanguage('en');
      });
    }
  });

  it.each([
    ['an error with words of its own', new Error('Wrong password'), 'Wrong password'],
    ['a value that is no error', 'unknown', 'Failed to change password'],
    [
      'a rate limit',
      new RateLimitError('Too many requests', 30),
      'Too many attempts. Please try again in 30s.',
    ],
  ])('says %s above the button, without a toast', async (_case, error, text) => {
    const user = userEvent.setup();
    mockApi.changePassword.mockRejectedValueOnce(error);
    render(<Profile />);
    await fillPasswords(user);

    await user.click(getUpdate());

    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    expect(mockToast).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Current Password')).toHaveValue('OldPassword1!@#');
  });

  it.each([
    [
      'a wrong current password',
      new HttpError('Refused', 400, 'current_password_incorrect'),
      'Current password is incorrect.',
    ],
    ['a failure', 'unknown', 'Failed to change password'],
  ])(
    'tells %s that comes after the person left the page in a toast',
    async (_case, error, description) => {
      const user = userEvent.setup();
      const answer = deferred<never>();
      mockApi.changePassword.mockReturnValueOnce(answer.promise);
      const { unmount } = render(<Profile />);
      await fillPasswords(user);
      await user.click(getUpdate());

      unmount();
      await act(async () => answer.reject(error));

      expect(mockToast).toHaveBeenCalledExactlyOnceWith({ description, variant: 'destructive' });
    }
  );
});
