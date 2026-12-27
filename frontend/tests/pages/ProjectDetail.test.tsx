import { describe, it, expect, vi, beforeEach, afterEach, afterAll, onTestFinished } from 'vitest';
import { useState } from 'react';

// The assistant hooks are chosen when components/assistant is first imported, so the
// flag is set before any import below runs.
vi.hoisted(() => vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true'));

// The stub above must not outlive this file.
afterAll(() => {
  vi.unstubAllEnvs();
});
import { onlineManager, QueryClient } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import ProjectDetail from '@/pages/ProjectDetail';
import i18n from '@/i18n';
import { HttpError } from '@/lib/api';
import { ForbiddenError, NetworkError, RateLimitError, ServerError } from '@/lib/errors';
import { queryKeys } from '@/lib/queryKeys';
import { useTitleReady } from '@/hooks/useDocumentTitle';
import { STORAGE_PREFIX } from '@/components/assistant/history-storage';
import { listenForProjectsLeft } from '@/components/assistant/project-left-broadcast';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';
import { reconnect } from '@tests/support/reconnect';
import { deferred } from '@tests/support/deferred';
import { AssistantUIProvider, useAssistantUI } from '@/contexts/AssistantUIContext';
import {
  createProject,
  createProjectWithRole,
  createOpinion,
  createMember,
  createProjectInvitation,
  createCalculationResult,
} from '@tests/factories/project';

// Use vi.hoisted for mock variables
const { mockApi, mockToast, mockNavigate, mockDownloadBlob } = vi.hoisted(() => ({
  mockApi: {
    getProject: vi.fn(),
    getOpinions: vi.fn(),
    getResult: vi.fn(),
    getMembers: vi.fn(),
    getProjectInvitations: vi.fn(),
    createOrUpdateOpinion: vi.fn(),
    deleteOpinion: vi.fn(),
    deleteProject: vi.fn(),
    removeMember: vi.fn(),
    leaveProject: vi.fn(),
    revokeInvitation: vi.fn(),
    transferOwnership: vi.fn(),
    exportProjectResult: vi.fn(),
  },
  mockToast: vi.fn(),
  mockDownloadBlob: vi.fn(),
  mockNavigate: vi.fn(),
}));

// Mock useParams
const address = vi.hoisted(() => ({ id: 'project-1' }));
vi.mock('react-router', async () => {
  const actual = await vi.importActual('react-router');
  return {
    ...actual,
    useParams: () => address,
    useNavigate: () => mockNavigate,
  };
});

// Mock api (keep HttpError from original module)
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    api: mockApi,
    HttpError: actual.HttpError,
  };
});

// Mock useToast
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

// Mock the download helper so clicking export does not touch DOM/URL APIs
vi.mock('@/lib/download', () => ({
  downloadBlob: mockDownloadBlob,
  downloadJson: vi.fn(),
}));

// Mock useAuth
vi.mock('@/contexts/AuthContext', async () =>
  (await import('@tests/utils')).authenticatedAuthMock((await import('@tests/factories/user')).createUser({ id: 'user-1' }))
);

// Drive the responsive layout deterministically. The page renders a single
// layout for the active breakpoint, so tests choose desktop (grid + collapsible
// team) or mobile (tabs) by flipping this flag instead of relying on both
// layouts coexisting in the DOM.
const { mediaState } = vi.hoisted(() => ({ mediaState: { isDesktop: true } }));
vi.mock('@/hooks/use-media-query', () => ({
  useMediaQuery: () => mediaState.isDesktop,
}));

vi.mock('framer-motion', () => framerMotionMock);

// Reset to the desktop layout before every test; mobile-specific tests opt in.
beforeEach(() => {
  mediaState.isDesktop = true;
  // The router is mocked, and the page asks the browser itself where the person is.
  window.history.replaceState(null, '', '/projects/project-1');
});

type User = ReturnType<typeof userEvent.setup>;

const press = async (user: User, button: HTMLElement) => {
  button.focus();
  await user.keyboard('{Enter}');
};

/** The two ways of answering a question with no. */
const REFUSALS = [
  ['Escape', (user: User) => user.keyboard('{Escape}')],
  ['Cancel', (user: User) => press(user, screen.getByRole('button', { name: /^(cancel|keep invitation)$/i }))],
] as const;

const CANNOT_UNDO = 'This action cannot be undone.';

const defaultSetup = () => {
  const project = createProjectWithRole({
    id: 'project-1',
    name: 'Test Project',
    description: 'Test Description',
    role: 'admin',
  });

  mockApi.getProject.mockResolvedValue(project);
  mockApi.getOpinions.mockResolvedValue([]);
  mockApi.getResult.mockResolvedValue(null);
  mockApi.getMembers.mockResolvedValue([]);
  mockApi.getProjectInvitations.mockResolvedValue([]);

  return { project };
};

describe('ProjectDetail', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('shows loading spinner initially', () => {
    // Don't resolve promises immediately
    mockApi.getProject.mockReturnValue(new Promise(() => {}));
    mockApi.getOpinions.mockReturnValue(new Promise(() => {}));
    mockApi.getResult.mockReturnValue(new Promise(() => {}));
    mockApi.getMembers.mockReturnValue(new Promise(() => {}));
    mockApi.getProjectInvitations.mockReturnValue(new Promise(() => {}));

    render(<ProjectDetail />);

    expect(screen.getByRole('status')).toBeInTheDocument();
  });

  it('renders project name and description', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText('Test Project')).toBeInTheDocument();
      expect(screen.getByText('Test Description')).toBeInTheDocument();
    });
  });

  it.each([
    ['en', 'Project: Test Project - BeCoMe', 'Page Not Found - BeCoMe'],
    ['cs', 'Projekt: Test Project - BeCoMe', 'Stránka nenalezena - BeCoMe'],
  ])('gives the page the title of what it shows, in %s', async (language, projectTitle, notFoundTitle) => {
    await i18n.changeLanguage(language);
    onTestFinished(async () => {
      await i18n.changeLanguage('en');
    });
    const { unmount } = render(<ProjectDetail />);
    await waitFor(() => expect(document.title).toBe(projectTitle));
    unmount();

    mockApi.getProject.mockResolvedValue(null);
    render(<ProjectDetail />);
    await waitFor(() => expect(document.title).toBe(notFoundTitle));
  });

  it('does not call its title ready after a failed load, while the redirect is on its way', async () => {
    const Probe = () => <p>{useTitleReady() ? 'title ready' : 'title not ready'}</p>;
    mockApi.getMembers.mockRejectedValue(new HttpError('gone', 404));
    render(<><Probe /><ProjectDetail /></>);

    await screen.findByRole('heading', { name: 'Test Project' });
    expect(mockNavigate).toHaveBeenCalledWith('/projects');
    expect(screen.getByText('title not ready')).toBeInTheDocument();
  });

  it('renders scale information', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText(/Scale: 0-100 %/)).toBeInTheDocument();
    });
  });

  it('renders admin action buttons for admin users', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /invite experts/i })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /delete/i })).toBeInTheDocument();
    });
  });

  it('hides admin buttons for expert users', async () => {
    mockApi.getProject.mockResolvedValue(createProjectWithRole({ role: 'expert' }));

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /invite experts/i })).not.toBeInTheDocument();
    });
  });

  it('renders back to projects link', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('link', { name: /projects/i })).toHaveAttribute('href', '/projects');
    });
  });

  it('explains that an example project team is fictional', async () => {
    mockApi.getProject.mockResolvedValue(
      createProjectWithRole({ id: 'project-1', role: 'admin', is_example: true }),
    );

    render(<ProjectDetail />);

    expect(await screen.findByText('This is an example project')).toBeInTheDocument();
  });

  it.each([
    [
      'en',
      'Invite Experts',
      'The example project takes no invitations, so create your own project to invite experts.',
    ],
    [
      'cs',
      'Pozvat experty',
      'Do ukázkového projektu nelze nikoho pozvat, experty můžete zvát do vlastního projektu.',
    ],
  ])('tells the admin of an example project why nobody can be invited (%s)', async (language, name, reason) => {
    const user = userEvent.setup();
    mockApi.getProject.mockResolvedValue(
      createProjectWithRole({ id: 'project-1', role: 'admin', is_example: true }),
    );
    await i18n.changeLanguage(language);

    try {
      render(<ProjectDetail />);

      const button = await screen.findByRole('button', { name });
      expect(screen.getByText(reason)).toBeInTheDocument();
      expect(button).toHaveAttribute('aria-disabled', 'true');
      expect(button).toHaveAccessibleDescription(reason);

      await user.click(button);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('gives an expert of an example project no reason about inviting', async () => {
    mockApi.getProject.mockResolvedValue(
      createProjectWithRole({ id: 'project-1', role: 'expert', is_example: true }),
    );

    render(<ProjectDetail />);

    expect(await screen.findByText('This is an example project')).toBeInTheDocument();
    expect(screen.queryByText(/example project takes no invitations/)).not.toBeInTheDocument();
  });

  it('gives the invite button of an ordinary project no description', async () => {
    render(<ProjectDetail />);

    const button = await screen.findByRole('button', { name: 'Invite Experts' });
    expect(button).not.toHaveAttribute('aria-describedby');
  });

  it('shows no banner on an ordinary project', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText('Test Project')).toBeInTheDocument();
    });
    expect(screen.queryByText('This is an example project')).not.toBeInTheDocument();
  });
});

describe('ProjectDetail - Opinion Form Prefill', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('pre-fills form with empty position when opinion has no position', async () => {
    const existingOpinion = createOpinion({
      user_id: 'user-1',
      position: '',
      lower_bound: 20,
      peak: 50,
      upper_bound: 80,
    });
    mockApi.getOpinions.mockResolvedValue([existingOpinion]);

    render(<ProjectDetail />);

    await waitFor(() => {
      const positionInputs = screen.getAllByLabelText('Position');
      expect(positionInputs[0]).toHaveValue('');
    });
  });
});

describe('ProjectDetail - Team Section', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('displays team member count', async () => {
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /team.*2 members/i })).toBeInTheDocument();
    });
  });

  it('team section is expanded by default', async () => {
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);

    render(<ProjectDetail />);

    // Team content should be visible without clicking the trigger (teamOpen defaults to true)
    await waitFor(() => {
      expect(screen.getAllByText('Jane Smith').length).toBeGreaterThan(0);
    });

    // Collapsible trigger shows member count, and the section is already expanded
    expect(screen.getByRole('button', { name: /team.*2 members/i })).toBeInTheDocument();
  });

  it('can collapse team section', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /team.*2 members/i })).toBeInTheDocument();
    });

    // Click to collapse
    await user.click(screen.getByRole('button', { name: /team.*2 members/i }));

    // Team section should be collapsed after click
    await waitFor(() => {
      const trigger = screen.getByRole('button', { name: /team.*2 members/i });
      expect(trigger).toHaveAttribute('data-state', 'closed');
    });
  });

  it('makes a member the organizer after confirmation', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);
    mockApi.transferOwnership.mockResolvedValue(createProject({ id: 'project-1' }));

    render(<ProjectDetail />);

    // The "make organizer" action is shown for non-admin members in the admin view
    const transferButtons = await screen.findAllByRole('button', {
      name: /make jane smith the organizer/i,
    });
    await user.click(transferButtons[0]);

    await waitFor(() => {
      expect(screen.getByText('Change the organizer?')).toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: 'Make organizer' }));

    await waitFor(() => {
      expect(mockApi.transferOwnership).toHaveBeenCalledWith('project-1', 'user-2');
    });
  });

  it('shows the transfer wording, not the delete wording, while the transfer is pending', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);
    mockApi.transferOwnership.mockReturnValue(new Promise(() => {}));

    render(<ProjectDetail />);

    const transferButtons = await screen.findAllByRole('button', {
      name: /make jane smith the organizer/i,
    });
    await user.click(transferButtons[0]);
    await user.click(await screen.findByRole('button', { name: 'Make organizer' }));

    expect(await screen.findByText('Handing over...')).toBeInTheDocument();
    expect(screen.queryByText('Deleting...')).not.toBeInTheDocument();
  });
});

describe('ProjectDetail - Delete Project', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('opens delete confirmation modal', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /delete/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /delete/i }));

    await waitFor(() => {
      expect(screen.getByText('Delete Project?')).toBeInTheDocument();
    });
  });
});

describe('ProjectDetail - Pending Invitations Fetch', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('fetches project invitations on load', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(mockApi.getProjectInvitations).toHaveBeenCalledWith('project-1');
    });
  });

  it('shows the pending invitations to the project admin', async () => {
    mockApi.getProjectInvitations.mockResolvedValue([
      createProjectInvitation({ invitee_email: 'waiting@example.com' }),
    ]);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByText('waiting@example.com').length).toBeGreaterThan(0);
    });
  });

  it('does not request the invitation list for an expert', async () => {
    const project = createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' });
    mockApi.getProject.mockResolvedValue(project);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText('Test Project')).toBeInTheDocument();
    });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(mockApi.getProjectInvitations).not.toHaveBeenCalled();
  });
});

describe('ProjectDetail - Invitations after losing the admin role', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('hides cached pending invitations once the project reports the expert role', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);
    mockApi.getProjectInvitations.mockResolvedValue([
      createProjectInvitation({ invitee_email: 'waiting@example.com' }),
    ]);
    mockApi.transferOwnership.mockResolvedValue(createProject({ id: 'project-1' }));

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByText('waiting@example.com').length).toBeGreaterThan(0);
    });

    // The transfer refetches the project, which now reports the expert role.
    mockApi.getProject.mockResolvedValue(
      createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' }),
    );
    const transferButtons = await screen.findAllByRole('button', {
      name: /make jane smith the organizer/i,
    });
    await user.click(transferButtons[0]);
    await user.click(await screen.findByRole('button', { name: 'Make organizer' }));

    await waitFor(() => {
      expect(screen.queryByText('waiting@example.com')).not.toBeInTheDocument();
    });
  });
});

describe('ProjectDetail - Member Profile Dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('opens profile dialog when clicking a member row', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByText('Jane Smith').length).toBeGreaterThan(0);
    });

    const memberRow = screen.getAllByRole('button', { name: 'Jane Smith' })[0];
    await user.click(memberRow);

    await waitFor(() => {
      expect(screen.getByRole('dialog')).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Jane Smith' })).toBeInTheDocument();
    });
  });

  it.each([
    [
      'the name button was pressed',
      async (user: ReturnType<typeof userEvent.setup>, nameButton: HTMLElement) => {
        nameButton.focus();
        await user.keyboard('{Enter}');
      },
    ],
    [
      'the row was clicked beside the name',
      async (user: ReturnType<typeof userEvent.setup>) => {
        await user.click(screen.getByText('jane@example.com'));
      },
    ],
  ])('gives focus back to the name button after %s', async (_case, open) => {
    const user = userEvent.setup();
    mockApi.getMembers.mockResolvedValue([
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', email: 'jane@example.com', role: 'expert' }),
    ]);
    render(<ProjectDetail />);
    const nameButton = await screen.findByRole('button', { name: 'Jane Smith' });

    await open(user, nameButton);
    await screen.findByRole('dialog');
    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(nameButton).toHaveFocus());
  });
});

describe('ProjectDetail - focus after closing a dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it.each([
    ['delete', 'admin', /^delete$/i, 'alertdialog'],
    ['invite', 'admin', /invite experts/i, 'dialog'],
    ['transfer', 'admin', /make jane smith the organizer/i, 'alertdialog'],
    ['leave', 'expert', /^leave project$/i, 'alertdialog'],
  ] as const)('returns to the %s button', async (_case, role, name, dialogRole) => {
    const user = userEvent.setup();
    mockApi.getProject.mockResolvedValue(createProjectWithRole({ id: 'project-1', role }));
    mockApi.getMembers.mockResolvedValue([
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ]);
    render(<ProjectDetail />);
    const opener = await screen.findByRole('button', { name });

    opener.focus();
    await user.keyboard('{Enter}');
    await screen.findByRole(dialogRole);
    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole(dialogRole)).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
  });
});

describe('ProjectDetail - Invitations 403 handling', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders page normally when a stale admin role gets 403 from the invitations endpoint', async () => {
    const project = createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'admin' });
    mockApi.getProject.mockResolvedValue(project);
    mockApi.getOpinions.mockResolvedValue([]);
    mockApi.getResult.mockResolvedValue(null);
    mockApi.getMembers.mockResolvedValue([]);
    mockApi.getProjectInvitations.mockRejectedValue(new HttpError('Forbidden', 403));

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText('Test Project')).toBeInTheDocument();
    });
    expect(mockApi.getProjectInvitations).toHaveBeenCalledWith('project-1');
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('shows error toast and navigates away on non-403 invitation error', async () => {
    const project = createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'admin' });
    mockApi.getProject.mockResolvedValue(project);
    mockApi.getOpinions.mockResolvedValue([]);
    mockApi.getResult.mockResolvedValue(null);
    mockApi.getMembers.mockResolvedValue([]);
    mockApi.getProjectInvitations.mockRejectedValue(new HttpError('Server Error', 500));

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({ variant: 'destructive' }),
      );
      expect(mockNavigate).toHaveBeenCalledWith('/projects');
    });
  });
});

describe('ProjectDetail - Opinion Form Validations', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('blocks save and shows an inline error when peak > upper (order violation)', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: 'Save Opinion' }).length).toBeGreaterThan(0);
    });

    const positionInputs = screen.getAllByLabelText('Position');
    await user.type(positionInputs[0], 'Manager');

    const lowerInputs = screen.getAllByLabelText('Lowest');
    await user.type(lowerInputs[0], '20');

    const peakInputs = screen.getAllByLabelText('Best guess');
    await user.type(peakInputs[0], '90');

    const upperInputs = screen.getAllByLabelText('Highest');
    await user.type(upperInputs[0], '80');

    const saveButtons = screen.getAllByRole('button', { name: 'Save Opinion' });
    await user.click(saveButtons[0]);

    await waitFor(() => {
      expect(
        screen.getAllByText('The highest value must not be below the best guess').length
      ).toBeGreaterThan(0);
    });
    expect(mockApi.createOrUpdateOpinion).not.toHaveBeenCalled();
  });

  it('blocks save and shows an inline error when lower > peak', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: 'Save Opinion' }).length).toBeGreaterThan(0);
    });

    const positionInputs = screen.getAllByLabelText('Position');
    await user.type(positionInputs[0], 'Manager');

    const lowerInputs = screen.getAllByLabelText('Lowest');
    await user.type(lowerInputs[0], '60');

    const peakInputs = screen.getAllByLabelText('Best guess');
    await user.type(peakInputs[0], '40');

    const upperInputs = screen.getAllByLabelText('Highest');
    await user.type(upperInputs[0], '80');

    const saveButtons = screen.getAllByRole('button', { name: 'Save Opinion' });
    await user.click(saveButtons[0]);

    await waitFor(() => {
      expect(
        screen.getAllByText('The lowest value must not be above the best guess').length
      ).toBeGreaterThan(0);
    });
    expect(mockApi.createOrUpdateOpinion).not.toHaveBeenCalled();
  });

  it('blocks save and shows an inline error when values outside scale range', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: 'Save Opinion' }).length).toBeGreaterThan(0);
    });

    const positionInputs = screen.getAllByLabelText('Position');
    await user.type(positionInputs[0], 'Manager');

    // scale_min=0, scale_max=100. Use lower=-5 which is outside range
    const lowerInputs = screen.getAllByLabelText('Lowest');
    await user.type(lowerInputs[0], '-5');

    const peakInputs = screen.getAllByLabelText('Best guess');
    await user.type(peakInputs[0], '50');

    const upperInputs = screen.getAllByLabelText('Highest');
    await user.type(upperInputs[0], '80');

    const saveButtons = screen.getAllByRole('button', { name: 'Save Opinion' });
    await user.click(saveButtons[0]);

    await waitFor(() => {
      expect(
        screen.getAllByText('Values must be within scale range: 0-100').length
      ).toBeGreaterThan(0);
    });
    expect(mockApi.createOrUpdateOpinion).not.toHaveBeenCalled();
  });
});

const UNAVAILABLE = 'The service is temporarily unavailable. Please try again in a moment.';

/** Fills the empty opinion form of the rendered page with a valid opinion and saves it. */
const saveOpinion = async () => {
  const user = userEvent.setup();
  const save = await screen.findByRole('button', { name: 'Save Opinion' });
  await user.type(screen.getByLabelText('Position'), 'Manager');
  await user.type(screen.getByLabelText('Lowest'), '20');
  await user.type(screen.getByLabelText('Best guess'), '50');
  await user.type(screen.getByLabelText('Highest'), '80');
  await user.click(save);
};

describe('ProjectDetail - Opinion Save', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('saves opinion successfully and shows success toast', async () => {
    mockApi.createOrUpdateOpinion.mockResolvedValue(undefined);

    render(<ProjectDetail />);
    await saveOpinion();

    await waitFor(() => {
      expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledWith('project-1', {
        position: 'Manager',
        lower_bound: 20,
        peak: 50,
        upper_bound: 80,
      });
      expect(mockToast).toHaveBeenCalledWith({ title: 'Opinion saved' });
    });
  });

  it('says above the button that the save failed, when nothing more is known', async () => {
    mockApi.createOrUpdateOpinion.mockRejectedValue('string error');

    render(<ProjectDetail />);
    await saveOpinion();

    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to save');
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('sends a save at once without a network, keeps what was typed and does not send it again', async () => {
    const user = userEvent.setup();
    mockApi.createOrUpdateOpinion.mockRejectedValue(new NetworkError('offline'));

    render(<ProjectDetail />);

    const save = await screen.findByRole('button', { name: 'Save Opinion' });
    const fields = [
      [screen.getByLabelText('Position'), 'Manager'],
      [screen.getByLabelText('Lowest'), '20'],
      [screen.getByLabelText('Best guess'), '50'],
      [screen.getByLabelText('Highest'), '80'],
    ] as const;
    for (const [input, typed] of fields) {
      await user.type(input, typed);
    }
    const expectTypedValues = () => {
      for (const [input, typed] of fields) {
        expect(input).toHaveDisplayValue(typed);
      }
    };
    onlineManager.setOnline(false);
    onTestFinished(() => onlineManager.setOnline(true));

    await user.click(save);

    expect(await screen.findByRole('alert')).toHaveTextContent(UNAVAILABLE);
    expect(save).toBeEnabled();
    expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledTimes(1);
    expectTypedValues();

    const readsBefore = mockApi.getOpinions.mock.calls.length;
    await reconnect();
    await waitFor(() => expect(mockApi.getOpinions.mock.calls.length).toBeGreaterThan(readsBefore));

    expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledTimes(1);
    expectTypedValues();
  });

  it('sends one save however often the button is pressed', async () => {
    mockApi.createOrUpdateOpinion.mockReturnValue(new Promise(() => {}));
    render(<ProjectDetail />);
    const user = userEvent.setup();
    const button = await screen.findByRole('button', { name: 'Save Opinion' });
    await user.type(screen.getByLabelText('Position'), 'Manager');
    await user.type(screen.getByLabelText('Lowest'), '20');
    await user.type(screen.getByLabelText('Best guess'), '50');
    await user.type(screen.getByLabelText('Highest'), '80');

    // Both presses land before the page has drawn the first one.
    await act(async () => {
      fireEvent.click(button);
      fireEvent.click(button);
    });

    expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledTimes(1);
    expect(button).toHaveAttribute('aria-busy', 'true');
  });

  it.each([
    ['403', new ForbiddenError('Forbidden'), 'Failed to save', true],
    ['404', new HttpError('Not found', 404), 'Failed to save', true],
    ['422', new HttpError('Unprocessable', 422), 'Failed to save', true],
    ['429', new RateLimitError('Slow down'), 'Too many attempts. Please wait a moment and try again.', false],
    ['500', new ServerError('Broken', 500), UNAVAILABLE, false],
    ['a lost connection', new NetworkError('offline'), UNAVAILABLE, false],
  ])('keeps the answer to %s above the button until it is out of date', async (_, error, text, aboutInput) => {
    const user = userEvent.setup();
    mockApi.createOrUpdateOpinion.mockRejectedValueOnce(error).mockResolvedValue(undefined);
    render(<ProjectDetail />);
    await saveOpinion();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(text);
    expect(mockToast).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText('Position'), ' of a unit');

    if (aboutInput) expect(screen.queryByText(text)).not.toBeInTheDocument();
    else expect(screen.getByText(text)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    await waitFor(() => expect(mockToast).toHaveBeenCalledWith({ title: 'Opinion saved' }));
    expect(screen.queryByText(text)).not.toBeInTheDocument();
  });

  // On the page the strip alone says it, which the tests above hold.
  it.each([
    ['left the page', (page: ReturnType<typeof render>) => page.unmount()],
    [
      'gone to another project',
      (page: ReturnType<typeof render>) => {
        address.id = 'project-2';
        page.rerender(<ProjectDetail />);
      },
    ],
  ])('says by a toast that a save failed after the person has %s', async (_, leave) => {
    onTestFinished(() => {
      address.id = 'project-1';
    });
    const save = deferred<void>();
    mockApi.createOrUpdateOpinion.mockReturnValue(save.promise);
    const page = render(<ProjectDetail />);
    await saveOpinion();
    await waitFor(() => expect(mockApi.createOrUpdateOpinion).toHaveBeenCalled());

    leave(page);
    await act(async () => save.reject(new ServerError('Broken', 500)));

    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledExactlyOnceWith({
        title: 'Error',
        description: UNAVAILABLE,
        variant: 'destructive',
      }),
    );
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
  });

  it.each(['Results', 'Team'])(
    'says by a toast, and keeps above the button, a save that failed while the %s tab is open',
    async (tab) => {
      mediaState.isDesktop = false;
      const user = userEvent.setup();
      const save = deferred<void>();
      mockApi.createOrUpdateOpinion.mockReturnValue(save.promise);
      render(<ProjectDetail />);
      await saveOpinion();
      await waitFor(() => expect(mockApi.createOrUpdateOpinion).toHaveBeenCalled());

      await user.click(screen.getByRole('tab', { name: tab }));
      await act(async () => save.reject(new ServerError('Broken', 500)));

      await waitFor(() =>
        expect(mockToast).toHaveBeenCalledExactlyOnceWith({
          title: 'Error',
          description: UNAVAILABLE,
          variant: 'destructive',
        }),
      );
      await user.click(screen.getByRole('tab', { name: 'Opinions' }));
      expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    },
  );

  it('has no toast for a failed save once the columns show the form beside the other tab', async () => {
    mediaState.isDesktop = false;
    const user = userEvent.setup();
    const save = deferred<void>();
    mockApi.createOrUpdateOpinion.mockReturnValue(save.promise);
    const { rerender } = render(<ProjectDetail />);
    await saveOpinion();
    await waitFor(() => expect(mockApi.createOrUpdateOpinion).toHaveBeenCalled());
    await user.click(screen.getByRole('tab', { name: 'Results' }));

    mediaState.isDesktop = true;
    rerender(<ProjectDetail />);
    await act(async () => save.reject(new ServerError('Broken', 500)));

    expect(await screen.findByRole('alert')).toHaveTextContent(UNAVAILABLE);
    expect(mockToast).not.toHaveBeenCalled();
  });

  it('keeps the refusal and what was typed when the layout changes, without saying it again', async () => {
    mockApi.createOrUpdateOpinion.mockRejectedValue(new ServerError('Broken', 500));
    const { rerender } = render(<ProjectDetail />);
    await saveOpinion();
    await screen.findByRole('alert');

    mediaState.isDesktop = false;
    rerender(<ProjectDetail />);

    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Position')).toHaveValue('Manager');
    expect(screen.getByLabelText('Best guess')).toHaveValue('50');
  });

  it('drops a refusal with the opinion it was about', async () => {
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([
      createOpinion({ user_id: 'user-1', position: 'Manager', lower_bound: 20, peak: 50, upper_bound: 80 }),
    ]);
    mockApi.createOrUpdateOpinion.mockRejectedValue(new ServerError('Broken', 500));
    mockApi.deleteOpinion.mockResolvedValue(undefined);
    render(<ProjectDetail />);
    await user.type(await screen.findByLabelText('Position'), ' of a unit');
    await user.click(screen.getByRole('button', { name: 'Update Opinion' }));
    await screen.findByText(UNAVAILABLE);

    await user.click(screen.getByRole('button', { name: 'Delete my opinion' }));
    mockApi.getOpinions.mockResolvedValue([]);
    await user.click(screen.getByRole('button', { name: 'Delete opinion' }));

    await screen.findByRole('button', { name: 'Save Opinion' });
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
  });

  it('leaves a refusal behind with its project', async () => {
    onTestFinished(() => {
      address.id = 'project-1';
    });
    mockApi.createOrUpdateOpinion.mockRejectedValue(new ServerError('Broken', 500));
    const { rerender } = render(<ProjectDetail />);
    await saveOpinion();
    await screen.findByText(UNAVAILABLE);

    address.id = 'project-2';
    rerender(<ProjectDetail />);

    await screen.findByRole('button', { name: 'Save Opinion' });
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
  });
});

describe('ProjectDetail - Delete Opinion', () => {
  const existingOpinion = createOpinion({
    user_id: 'user-1',
    position: 'Manager',
    lower_bound: 20,
    peak: 50,
    upper_bound: 80,
  });

  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
    mockApi.getOpinions.mockResolvedValue([existingOpinion]);
    mockApi.deleteOpinion.mockResolvedValue(undefined);
  });

  const askToDelete = async (user: User) => {
    const { rerender } = render(<ProjectDetail />);
    const opener = await screen.findByRole('button', { name: 'Delete my opinion' });
    await press(user, opener);
    return { opener, rerender, question: await screen.findByRole('alertdialog') };
  };

  it('asks before deleting anything', async () => {
    const user = userEvent.setup();

    const { question } = await askToDelete(user);

    expect(question).toHaveAccessibleName('Delete your opinion?');
    expect(question).toHaveAccessibleDescription(
      'Your position and estimate will be removed and the result recalculated without them. You can enter a new opinion later. This action cannot be undone.',
    );
    expect(mockApi.deleteOpinion).not.toHaveBeenCalled();
  });

  it.each(REFUSALS)('deletes nothing on %s and gives the focus back to the button', async (_case, close) => {
    const user = userEvent.setup();
    const { opener } = await askToDelete(user);

    await close(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
    expect(mockApi.deleteOpinion).not.toHaveBeenCalled();
  });

  it('keeps the question open when the layout changes under it', async () => {
    const user = userEvent.setup();
    const { rerender, question } = await askToDelete(user);

    mediaState.isDesktop = false;
    rerender(<ProjectDetail />);

    expect(screen.getByRole('tab', { name: 'Opinions', hidden: true })).toBeInTheDocument();
    expect(screen.getByRole('alertdialog')).toBe(question);
  });

  it('moves the focus to the heading of the card once confirmed', async () => {
    const user = userEvent.setup();
    await askToDelete(user);
    const refetch = deferred<unknown[]>();
    mockApi.getOpinions.mockReturnValue(refetch.promise);

    await press(user, screen.getByRole('button', { name: 'Delete opinion' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    const heading = screen.getByRole('heading', { name: 'Your Opinion' });
    await waitFor(() => expect(heading).toHaveFocus());
    // The link is still there: the list without the opinion arrives only now.
    await act(async () => refetch.resolve([]));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Delete my opinion' })).not.toBeInTheDocument(),
    );
    expect(heading).toHaveFocus();
    expect(mockApi.deleteOpinion).toHaveBeenCalledExactlyOnceWith('project-1');
    expect(mockToast).toHaveBeenCalledWith({ title: 'Opinion deleted' });
  });

  it('keeps the question open and says why when the deletion is refused', async () => {
    const user = userEvent.setup();
    mockApi.deleteOpinion.mockRejectedValue(new HttpError('Delete failed', 409));
    await askToDelete(user);

    await press(user, screen.getByRole('button', { name: 'Delete opinion' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to delete opinion',
          variant: 'destructive',
        }),
      );
    });
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName('Delete your opinion?');
  });

  it('closes the question when the opinion is gone already', async () => {
    const user = userEvent.setup();
    mockApi.deleteOpinion.mockRejectedValue(new HttpError('Opinion not found', 404));
    await askToDelete(user);
    mockApi.getOpinions.mockResolvedValue([]);

    await press(user, screen.getByRole('button', { name: 'Delete opinion' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Your Opinion' })).toHaveFocus());
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Delete my opinion' })).not.toBeInTheDocument(),
    );
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' }));
  });
});

describe('ProjectDetail - Delete Project Flow', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('deletes project successfully and navigates to projects', async () => {
    const user = userEvent.setup();
    mockApi.deleteProject.mockResolvedValue(undefined);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^delete$/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^delete$/i }));

    await waitFor(() => {
      expect(screen.getByText('Delete Project?')).toBeInTheDocument();
    });

    const dialog = screen.getByRole('alertdialog');
    const confirmButton = within(dialog).getByRole('button', { name: /delete/i });
    await user.click(confirmButton);

    await waitFor(() => {
      expect(mockApi.deleteProject).toHaveBeenCalledWith('project-1');
      expect(mockToast).toHaveBeenCalledWith({ title: 'Project deleted' });
      expect(mockNavigate).toHaveBeenCalledWith('/projects');
    });
  });

  it('shows error toast when delete project fails', async () => {
    const user = userEvent.setup();
    mockApi.deleteProject.mockRejectedValue(new Error('Delete failed'));

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^delete$/i })).toBeInTheDocument();
    });

    // Open delete modal - click the "Delete" button in the header
    await user.click(screen.getByRole('button', { name: /^delete$/i }));

    await waitFor(() => {
      expect(screen.getByText('Delete Project?')).toBeInTheDocument();
    });

    // Inside the modal, find the confirm delete button within the dialog
    const dialog = screen.getByRole('alertdialog');
    const confirmButton = within(dialog).getByRole('button', { name: /delete/i });
    await user.click(confirmButton);

    await waitFor(() => {
      expect(mockApi.deleteProject).toHaveBeenCalledWith('project-1');
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to delete project',
          variant: 'destructive',
        }),
      );
    });
  });
});

describe('ProjectDetail - Leave Project', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
    mockApi.getProject.mockResolvedValue(
      createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' })
    );
  });

  const openLeaveDialog = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole('button', { name: /^leave project$/i }));
    await waitFor(() => {
      expect(screen.getByText('Leave this project?')).toBeInTheDocument();
    });
    return screen.getByRole('alertdialog');
  };

  const expectDialogOpenAndProjectRefetched = async (callsBefore: number) => {
    await waitFor(() => {
      expect(mockApi.getProject.mock.calls.length).toBeGreaterThan(callsBefore);
    });
    expect(screen.getByText('Leave this project?')).toBeInTheDocument();
  };

  it('shows the Leave project button to an expert', async () => {
    render(<ProjectDetail />);

    expect(await screen.findByRole('button', { name: /^leave project$/i })).toBeInTheDocument();
  });

  it('does not show the Leave project button to the admin', async () => {
    mockApi.getProject.mockResolvedValue(
      createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'admin' })
    );

    render(<ProjectDetail />);

    await screen.findByText('Test Project');
    expect(screen.queryByRole('button', { name: /leave project/i })).not.toBeInTheDocument();
  });

  it('leaves the project after confirmation and goes to the projects list', async () => {
    const user = userEvent.setup();
    mockApi.leaveProject.mockResolvedValue(undefined);

    render(<ProjectDetail />);

    const invalidateSpy = vi.spyOn(QueryClient.prototype, 'invalidateQueries');

    const dialog = await openLeaveDialog(user);
    expect(
      within(dialog).getByText(/if you submitted an opinion, it will be removed/i)
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: /^leave project$/i }));

    await waitFor(() => {
      expect(mockApi.leaveProject).toHaveBeenCalledWith('project-1');
      expect(mockToast).toHaveBeenCalledWith({ title: 'You left the project' });
      expect(mockNavigate).toHaveBeenCalledWith('/projects');
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.projects, exact: true });
    invalidateSpy.mockRestore();
  });

  it('does nothing when the confirmation is cancelled', async () => {
    const user = userEvent.setup();

    render(<ProjectDetail />);

    const dialog = await openLeaveDialog(user);
    await user.click(within(dialog).getByRole('button', { name: /cancel/i }));

    await waitFor(() => {
      expect(screen.queryByText('Leave this project?')).not.toBeInTheDocument();
    });
    expect(mockApi.leaveProject).not.toHaveBeenCalled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('shows the fallback error toast and stays on the page when leaving fails', async () => {
    const user = userEvent.setup();
    mockApi.leaveProject.mockRejectedValue(new HttpError('Bad request', 400));

    render(<ProjectDetail />);

    const dialog = await openLeaveDialog(user);
    const callsBefore = mockApi.getProject.mock.calls.length;
    await user.click(within(dialog).getByRole('button', { name: /^leave project$/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to leave the project',
          variant: 'destructive',
        }),
      );
    });
    expect(mockNavigate).not.toHaveBeenCalled();
    await expectDialogOpenAndProjectRefetched(callsBefore);
  });

  it('explains that the organizer cannot leave when the API refuses with admin_cannot_leave', async () => {
    const user = userEvent.setup();
    mockApi.leaveProject.mockRejectedValue(
      new HttpError('The project admin cannot leave the project.', 409, 'admin_cannot_leave')
    );

    render(<ProjectDetail />);

    const dialog = await openLeaveDialog(user);
    const callsBefore = mockApi.getProject.mock.calls.length;
    await user.click(within(dialog).getByRole('button', { name: /^leave project$/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          description:
            'The organizer cannot leave the project. Make another member the organizer first.',
          variant: 'destructive',
        }),
      );
    });
    expect(mockNavigate).not.toHaveBeenCalled();
    await expectDialogOpenAndProjectRefetched(callsBefore);
  });
});

describe('ProjectDetail - Remove Member', () => {
  const john = createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' });
  const jane = createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' });
  const max = createMember({ user_id: 'user-3', first_name: 'Max', last_name: 'Weber', role: 'expert' });

  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
    mockApi.getMembers.mockResolvedValue([john, jane, max]);
    mockApi.removeMember.mockResolvedValue(undefined);
    // Their rows follow the members', and the only control there takes an invitation back.
    mockApi.getProjectInvitations.mockResolvedValue([createProjectInvitation({ id: 'inv-9' })]);
  });

  const askToRemove = async (user: ReturnType<typeof userEvent.setup>, name: string) => {
    render(<ProjectDetail />);
    const opener = await screen.findByRole('button', { name: `Remove ${name} from team` });
    await press(user, opener);
    return { opener, question: await screen.findByRole('alertdialog') };
  };

  it('asks before removing anything', async () => {
    const user = userEvent.setup();

    const { question } = await askToRemove(user, 'Jane Smith');

    expect(question).toHaveAccessibleName('Remove from the project?');
    expect(question).toHaveAccessibleDescription(
      'Jane Smith will lose access to the project. If they submitted an opinion, it will be removed and the result recalculated without it. This action cannot be undone.',
    );
    expect(mockApi.removeMember).not.toHaveBeenCalled();
  });

  it.each(REFUSALS)('removes nothing on %s and gives the focus back to the button', async (_case, close) => {
    const user = userEvent.setup();
    const { opener } = await askToRemove(user, 'Jane Smith');

    await close(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
    expect(mockApi.removeMember).not.toHaveBeenCalled();
  });

  it.each([
    ['the next row', 'Jane Smith', jane, [john, max], 'Max Weber'],
    ['the row before when the last one goes', 'Max Weber', max, [john, jane], 'Jane Smith'],
  ])('moves the focus to %s once confirmed', async (_case, name, removed, left, expected) => {
    const user = userEvent.setup();
    await askToRemove(user, name);
    const refetch = deferred<unknown[]>();
    mockApi.getMembers.mockReturnValue(refetch.promise);

    await press(user, screen.getByRole('button', { name: 'Remove member' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    const target = screen.getByRole('button', { name: expected });
    await waitFor(() => expect(target).toHaveFocus());
    // The row is still there: the list without it arrives only now.
    await act(async () => refetch.resolve(left));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument(),
    );
    expect(target).toHaveFocus();
    expect(mockApi.removeMember).toHaveBeenCalledExactlyOnceWith('project-1', removed.user_id);
    expect(mockToast).toHaveBeenCalledWith({ title: 'Member removed' });
  });

  it('keeps the question open and says why when the removal is refused', async () => {
    const user = userEvent.setup();
    mockApi.removeMember.mockRejectedValue(new HttpError('Remove failed', 409));
    await askToRemove(user, 'Jane Smith');
    const reads = mockApi.getMembers.mock.calls.length;

    await press(user, screen.getByRole('button', { name: 'Remove member' }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to remove member',
          variant: 'destructive',
        }),
      );
    });
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName('Remove from the project?');
    await waitFor(() => expect(mockApi.getMembers.mock.calls.length).toBeGreaterThan(reads));
  });

  it('closes the question when the member has left already', async () => {
    const user = userEvent.setup();
    mockApi.removeMember.mockRejectedValue(new HttpError('Member not found', 404));
    await askToRemove(user, 'Jane Smith');
    mockApi.getMembers.mockResolvedValue([john, max]);

    await press(user, screen.getByRole('button', { name: 'Remove member' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Max Weber' })).toHaveFocus(),
    );
    expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' }));
  });
});

describe('ProjectDetail - Revoke Invitation', () => {
  const sophie = createProjectInvitation({
    id: 'inv-9',
    invitee_first_name: 'Sophie',
    invitee_last_name: 'Wagner',
  });
  const lukas = createProjectInvitation({
    id: 'inv-10',
    invitee_first_name: 'Lukas',
    invitee_last_name: 'Braun',
  });

  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
    mockApi.getMembers.mockResolvedValue([
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
    ]);
    mockApi.getProjectInvitations.mockResolvedValue([sophie, lukas]);
    mockApi.revokeInvitation.mockResolvedValue(undefined);
  });

  const askToRevoke = async (user: User, name = 'Sophie Wagner') => {
    render(<ProjectDetail />);
    const opener = await screen.findByRole('button', { name: `Revoke the invitation for ${name}` });
    await press(user, opener);
    return { opener, question: await screen.findByRole('alertdialog') };
  };

  const confirm = (user: User) =>
    press(user, screen.getByRole('button', { name: 'Revoke invitation' }));

  it('asks before revoking anything, without calling it irreversible', async () => {
    const user = userEvent.setup();

    const { question } = await askToRevoke(user);

    expect(question).toHaveAccessibleName('Revoke the invitation?');
    expect(question).toHaveAccessibleDescription(
      'Sophie Wagner will no longer be able to join the project with it. You can invite them again.',
    );
    // Every id of the attribute names an element: there are no consequences to read here.
    for (const id of question.getAttribute('aria-describedby')?.split(' ') ?? []) {
      expect(document.getElementById(id)).toBeInTheDocument();
    }
    expect(within(question).getByRole('button', { name: 'Keep invitation' })).toHaveFocus();
    expect(within(question).queryByText(CANNOT_UNDO)).not.toBeInTheDocument();
    expect(mockApi.revokeInvitation).not.toHaveBeenCalled();
  });

  it.each(REFUSALS)('revokes nothing on %s and gives the focus back to the button', async (_case, close) => {
    const user = userEvent.setup();
    const { opener } = await askToRevoke(user);

    await close(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(opener).toHaveFocus());
    expect(mockApi.revokeInvitation).not.toHaveBeenCalled();
  });

  it.each([
    ['the next row', 'Sophie Wagner', sophie, [sophie, lukas], 'Revoke the invitation for Lukas Braun'],
    ['the row before when the last one goes', 'Lukas Braun', lukas, [sophie, lukas], 'Revoke the invitation for Sophie Wagner'],
    ['the member above when no invitation is left', 'Sophie Wagner', sophie, [sophie], 'John Doe'],
  ])('moves the focus to %s once confirmed', async (_case, name, revoked, invited, expected) => {
    const user = userEvent.setup();
    mockApi.getProjectInvitations.mockResolvedValue(invited);
    await askToRevoke(user, name);
    const refetch = deferred<unknown[]>();
    mockApi.getProjectInvitations.mockReturnValue(refetch.promise);

    await confirm(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    const target = screen.getByRole('button', { name: expected });
    await waitFor(() => expect(target).toHaveFocus());
    // The row is still there: the list without it arrives only now.
    await act(async () => refetch.resolve(invited.filter((inv) => inv !== revoked)));
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: `Revoke the invitation for ${name}` }),
      ).not.toBeInTheDocument(),
    );
    expect(target).toHaveFocus();
    expect(mockApi.revokeInvitation).toHaveBeenCalledExactlyOnceWith('project-1', revoked.id);
    expect(mockToast).toHaveBeenCalledWith({ title: 'Invitation revoked' });
  });

  it('keeps the question open, says why and reloads when the revocation is refused', async () => {
    const user = userEvent.setup();
    mockApi.revokeInvitation.mockRejectedValue(new HttpError('Bad request', 400));
    await askToRevoke(user);
    const callsBefore = mockApi.getProjectInvitations.mock.calls.length;

    await confirm(user);

    await waitFor(() => {
      expect(mockApi.getProjectInvitations.mock.calls.length).toBeGreaterThan(callsBefore);
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Error',
          description: 'Failed to revoke invitation',
          variant: 'destructive',
        }),
      );
    });
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName('Revoke the invitation?');
  });

  it('closes the question and says the invitation is gone when the invitee already answered it', async () => {
    const user = userEvent.setup();
    mockApi.revokeInvitation.mockRejectedValue(
      new HttpError('Invitation not found', 404, 'invitation_not_found')
    );
    await askToRevoke(user);
    const refetch = deferred<unknown[]>();
    mockApi.getProjectInvitations.mockReturnValue(refetch.promise);

    await confirm(user);

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    const target = screen.getByRole('button', { name: 'Revoke the invitation for Lukas Braun' });
    await waitFor(() => expect(target).toHaveFocus());
    await act(async () => refetch.resolve([lukas]));
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Revoke the invitation for Sophie Wagner' }),
      ).not.toBeInTheDocument(),
    );
    expect(target).toHaveFocus();
    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({
        description: 'This invitation no longer exists.',
        variant: 'destructive',
      }),
    );
  });
});

describe('ProjectDetail - Mobile Team Tab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('opens profile dialog from mobile team tab member click', async () => {
    const user = userEvent.setup();
    mediaState.isDesktop = false;
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);

    render(<ProjectDetail />);

    // Mobile renders tabs; the team tab must be activated before its content mounts.
    const teamTab = await screen.findByRole('tab', { name: /team/i });
    await user.click(teamTab);

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: 'Jane Smith' }),
      ).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Jane Smith' }));

    await waitFor(() => {
      expect(screen.getByRole('dialog')).toBeInTheDocument();
    });
  });
});

describe('ProjectDetail - Close Member Profile Dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('closes profile dialog when dismissed', async () => {
    const user = userEvent.setup();
    const members = [
      createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' }),
      createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' }),
    ];
    mockApi.getMembers.mockResolvedValue(members);

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getAllByText('Jane Smith').length).toBeGreaterThan(0);
    });

    // Open the dialog
    const memberRow = screen.getAllByRole('button', { name: 'Jane Smith' })[0];
    await user.click(memberRow);

    await waitFor(() => {
      expect(screen.getByRole('dialog')).toBeInTheDocument();
    });

    // Close the dialog by pressing Escape
    await user.keyboard('{Escape}');

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });
});

describe('ProjectDetail - Invite Modal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('opens invite modal when Invite Experts button is clicked', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /invite experts/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /invite experts/i }));

    await waitFor(() => {
      // InviteExpertModal renders a dialog with invite-related content
      expect(screen.getByRole('dialog')).toBeInTheDocument();
    });
  });
});

const expectOneSetOfEstimateFields = () => {
  for (const name of [/lowest/i, /best guess/i, /highest/i]) {
    expect(screen.getAllByRole('textbox', { name })).toHaveLength(1);
  }
};

describe('ProjectDetail - Responsive single layout', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('mounts the opinion form once on desktop (no duplicated estimate fields)', async () => {
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Save Opinion' })).toBeInTheDocument();
    });

    // One opinion form -> exactly one set of lower/peak/upper fields.
    // The old dual mount (desktop grid + mobile tabs together) rendered two sets.
    expectOneSetOfEstimateFields();
    expect(screen.getAllByRole('button', { name: 'Save Opinion' })).toHaveLength(1);
  });

  it('mounts the opinion form once on mobile (no duplicated estimate fields)', async () => {
    mediaState.isDesktop = false;
    render(<ProjectDetail />);

    // Opinions is the default-active tab, so its form is the only one mounted.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Save Opinion' })).toBeInTheDocument();
    });
    expectOneSetOfEstimateFields();
  });

  it('keeps the open tab, chart and calculations when the layout or the tab changes', async () => {
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([createOpinion()]);
    mockApi.getResult.mockResolvedValue(createCalculationResult());
    mediaState.isDesktop = false;
    const { rerender } = render(<ProjectDetail />);
    const expectOpen = () => {
      expect(screen.getByRole('tab', { name: 'Triangle' })).toHaveAttribute('aria-selected', 'true');
      expect(screen.getByRole('button', { name: /supporting calculations/i })).toHaveAttribute('aria-expanded', 'true');
    };

    await user.click(await screen.findByRole('tab', { name: 'Results' }));
    await user.click(screen.getByRole('tab', { name: 'Triangle' }));
    await user.click(screen.getByRole('button', { name: /supporting calculations/i }));

    mediaState.isDesktop = true;
    rerender(<ProjectDetail />);
    expect(screen.queryByRole('tab', { name: 'Results' })).not.toBeInTheDocument();
    expectOpen();

    mediaState.isDesktop = false;
    rerender(<ProjectDetail />);
    expect(screen.getByRole('tab', { name: 'Results' })).toHaveAttribute('aria-selected', 'true');
    expectOpen();

    await user.click(screen.getByRole('tab', { name: 'Opinions' }));
    expect(screen.queryByRole('tab', { name: 'Triangle' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Results' }));
    expectOpen();
  });

  it('focuses the visible invalid field on submit instead of dropping focus to the body', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Save Opinion' })).toBeInTheDocument();
    });

    // Singular getByLabelText also asserts each field exists exactly once.
    await user.type(screen.getByLabelText('Position'), 'Manager');
    await user.type(screen.getByLabelText('Lowest'), '60');
    await user.type(screen.getByLabelText('Best guess'), '40');
    await user.type(screen.getByLabelText('Highest'), '80');

    const lowerInput = screen.getByLabelText('Lowest');
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    // The order violation (lower > peak) makes zod flag the lower field; the
    // single mounted copy is the visible one, so error focus lands on it
    // rather than on a hidden duplicate (which left activeElement on <body>).
    await waitFor(() => {
      expect(document.activeElement).toBe(lowerInput);
    });
    expect(document.activeElement).not.toBe(document.body);
    expect(
      screen.getByText('The lowest value must not be above the best guess'),
    ).toBeInTheDocument();
    expect(mockApi.createOrUpdateOpinion).not.toHaveBeenCalled();
  });
});

describe('ProjectDetail - Result request failure', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('shows an inline error in the results section and keeps the page, without a toast or redirect', async () => {
    mockApi.getOpinions.mockResolvedValue([createOpinion({ user_id: 'other' })]);
    mockApi.getResult.mockRejectedValue(new HttpError('Server error', 500));

    render(<ProjectDetail />);

    expect(await screen.findByText('Test Project')).toBeInTheDocument();
    expect(await screen.findByText('Results could not be loaded.')).toBeInTheDocument();
    expect(screen.queryByText(/results will appear once experts submit/i)).not.toBeInTheDocument();
    expect(mockToast).not.toHaveBeenCalled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('requests the result again and shows it once Retry succeeds', async () => {
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([createOpinion({ user_id: 'other' })]);
    mockApi.getResult.mockRejectedValueOnce(new HttpError('Server error', 500));
    mockApi.getResult.mockResolvedValue(createCalculationResult());

    render(<ProjectDetail />);

    await user.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Best Compromise')).toBeInTheDocument();
    expect(mockApi.getResult).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('Results could not be loaded.')).not.toBeInTheDocument();
  });

  it('keeps the page and the error in place while a retry is in flight', async () => {
    const user = userEvent.setup();
    let resolveRetry: (value: ReturnType<typeof createCalculationResult>) => void = () => {};
    mockApi.getOpinions.mockResolvedValue([createOpinion({ user_id: 'other' })]);
    mockApi.getResult.mockRejectedValueOnce(new HttpError('Server error', 500));
    mockApi.getResult.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveRetry = resolve;
      })
    );

    render(<ProjectDetail />);

    await user.click(await screen.findByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(mockApi.getResult).toHaveBeenCalledTimes(2));

    expect(screen.getByText('Test Project')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByText(/results will appear once experts submit/i)).not.toBeInTheDocument();
    expect(screen.getByText('Results could not be loaded.')).toBeInTheDocument();

    resolveRetry(createCalculationResult());
    expect(await screen.findByText('Best Compromise')).toBeInTheDocument();
  });

  it.each([
    ['the wide', true],
    ['the narrow', false],
  ])('moves the focus from Retry to the results that have loaded, in %s layout', async (_case, isDesktop) => {
    mediaState.isDesktop = isDesktop;
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([createOpinion({ user_id: 'other' })]);
    mockApi.getResult
      .mockRejectedValueOnce(new HttpError('Server error', 500))
      .mockRejectedValueOnce(new HttpError('Server error', 500));
    render(<ProjectDetail />);
    if (!isDesktop) await user.click(await screen.findByRole('tab', { name: 'Results' }));
    const retry = await screen.findByRole('button', { name: 'Try again' });

    await press(user, retry);
    await waitFor(() => expect(mockApi.getResult).toHaveBeenCalledTimes(2));
    expect(retry).toHaveFocus();
    mockApi.getResult.mockResolvedValue(createCalculationResult());
    await press(user, screen.getByRole('button', { name: 'Try again' }));

    const result = await screen.findByText('Best Compromise');
    await waitFor(() => expect(document.body).not.toHaveFocus());
    expect(document.activeElement).toContainElement(result);
    // A browser focuses a plain element only with a tabindex; happy-dom focuses any.
    expect(document.activeElement).toHaveAttribute('tabindex');
    expect(screen.getByRole('main')).not.toHaveFocus();
  });

  it('still shows the empty state when the API answers with no result yet', async () => {
    // defaultSetup() resolves getResult to null, the API's 200 with a null body.
    render(<ProjectDetail />);

    expect(await screen.findByText(/results will appear once experts submit/i)).toBeInTheDocument();
    expect(screen.queryByText('Results could not be loaded.')).not.toBeInTheDocument();
  });
});

describe('ProjectDetail - Header Result Export', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
  });

  it('hides the export menu while there is no result yet', async () => {
    // defaultSetup() resolves getResult to null.
    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText('Test Project')).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: /export/i })).not.toBeInTheDocument();
  });

  it('hides the export menu when a result exists but there are no opinions', async () => {
    mockApi.getOpinions.mockResolvedValue([]);
    mockApi.getResult.mockResolvedValue(createCalculationResult());

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByText('Test Project')).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: /export/i })).not.toBeInTheDocument();
  });

  it('shows the export menu in the header once a result is available', async () => {
    mockApi.getOpinions.mockResolvedValue([createOpinion({ user_id: 'user-2' })]);
    mockApi.getResult.mockResolvedValue(createCalculationResult());

    render(<ProjectDetail />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /export/i })).toBeInTheDocument();
    });
  });

  it('exports a PDF from the header menu', async () => {
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([createOpinion({ user_id: 'user-2' })]);
    mockApi.getResult.mockResolvedValue(createCalculationResult());
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['pdf'], { type: 'application/pdf' }));

    render(<ProjectDetail />);

    const exportButton = await screen.findByRole('button', { name: /export/i });
    await user.click(exportButton);
    const pdfItem = await screen.findByRole('menuitem', { name: /pdf report/i });
    await user.click(pdfItem);

    await waitFor(() => {
      expect(mockApi.exportProjectResult).toHaveBeenCalledWith('project-1', 'pdf', 'en', 'light');
      expect(mockDownloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'test-project-results.pdf');
    });
  });
});

describe('ProjectDetail - assistant history of a left or lost project', () => {
  const OWN = `${STORAGE_PREFIX}:user-1:project-1`;
  const OTHER_PROJECT = `${STORAGE_PREFIX}:user-1:project-2`;
  const GENERAL = `${STORAGE_PREFIX}:user-1:general`;
  const OTHER_USER = `${STORAGE_PREFIX}:user-2:project-1`;
  const ALL_KEYS = [OWN, OTHER_PROJECT, GENERAL, OTHER_USER];

  const seedHistory = () => {
    ALL_KEYS.forEach((key) => window.sessionStorage.setItem(key, '[]'));
  };
  const storedKeys = () => ALL_KEYS.filter((key) => window.sessionStorage.getItem(key) !== null);

  // Stands for the panel: it is opened for a project and keeps it, as the real one does.
  const PanelProbe = ({ openFor }: { openFor: string }) => {
    const { projectId, openAssistant } = useAssistantUI();
    return (
      <>
        <button onClick={() => openAssistant(openFor)}>open panel</button>
        <output aria-label="panel project">{projectId ?? 'none'}</output>
      </>
    );
  };

  const renderWithPanel = (openFor = 'project-1') =>
    render(
      <AssistantUIProvider>
        <PanelProbe openFor={openFor} />
        <ProjectDetail />
      </AssistantUIProvider>
    );

  const leave = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole('button', { name: /^leave project$/i }));
    const dialog = await screen.findByRole('alertdialog');
    await user.click(within(dialog).getByRole('button', { name: /^leave project$/i }));
  };

  const deleteProject = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole('button', { name: /^delete$/i }));
    const dialog = await screen.findByRole('alertdialog');
    await user.click(within(dialog).getByRole('button', { name: /delete/i }));
  };

  const LEFT = { type: 'project-left', projectId: 'project-1' };
  let stopListening: () => void;

  beforeEach(() => {
    vi.clearAllMocks();
    window.sessionStorage.clear();
    seedHistory();
    defaultSetup();
    // The tab's channel, which App.tsx keeps open.
    FakeBroadcastChannel.reset();
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    stopListening = listenForProjectsLeft(() => {});
  });

  afterEach(() => {
    stopListening();
    vi.unstubAllGlobals();
    address.id = 'project-1';
  });

  describe('leaving', () => {
    beforeEach(() => {
      mockApi.getProject.mockResolvedValue(
        createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' })
      );
    });

    it('removes that project\'s history and keeps every other one', async () => {
      mockApi.leaveProject.mockResolvedValue(undefined);

      renderWithPanel();
      await leave(userEvent.setup());

      await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/projects'));
      expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]);
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
    });

    it('keeps the history when leaving fails', async () => {
      mockApi.leaveProject.mockRejectedValue(new HttpError('Bad request', 400));

      renderWithPanel();
      await leave(userEvent.setup());

      await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' })));
      expect(storedKeys()).toEqual(ALL_KEYS);
      expect(FakeBroadcastChannel.posted).toEqual([]);
    });

    it.each(['project-1', 'PROJECT-1'])('forgets a project whose address is %s', async (id) => {
      address.id = id;
      const user = userEvent.setup();
      mockApi.leaveProject.mockResolvedValue(undefined);

      renderWithPanel();
      await user.click(await screen.findByRole('button', { name: /open panel/i }));
      expect(screen.getByLabelText('panel project')).toHaveTextContent('project-1');
      await leave(user);

      await waitFor(() => expect(screen.getByLabelText('panel project')).toHaveTextContent('none'));
      expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]);
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
    });

    it('leaves a panel that was opened for another project alone', async () => {
      const user = userEvent.setup();
      mockApi.leaveProject.mockResolvedValue(undefined);

      renderWithPanel('project-2');
      await user.click(await screen.findByRole('button', { name: /open panel/i }));
      await leave(user);

      await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/projects'));
      expect(screen.getByLabelText('panel project')).toHaveTextContent('project-2');
    });
  });

  describe('deleting', () => {
    it('removes that project\'s history and keeps every other one', async () => {
      mockApi.deleteProject.mockResolvedValue(undefined);

      renderWithPanel();
      await deleteProject(userEvent.setup());

      await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/projects'));
      expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]);
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
    });

    it('keeps the history when deleting fails', async () => {
      mockApi.deleteProject.mockRejectedValue(new Error('Delete failed'));

      renderWithPanel();
      await deleteProject(userEvent.setup());

      await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' })));
      expect(storedKeys()).toEqual(ALL_KEYS);
      expect(FakeBroadcastChannel.posted).toEqual([]);
    });

    it('makes the panel forget the project it was opened for', async () => {
      const user = userEvent.setup();
      mockApi.deleteProject.mockResolvedValue(undefined);

      renderWithPanel();
      await user.click(await screen.findByRole('button', { name: /open panel/i }));
      await deleteProject(user);

      await waitFor(() => expect(screen.getByLabelText('panel project')).toHaveTextContent('none'));
    });
  });

  describe('losing access', () => {
    const mount = async () => {
      renderWithPanel();
      await waitFor(() => expect(mockApi.getProject).toHaveBeenCalled());
    };

    it('removes that project\'s history when the project answers 404', async () => {
      mockApi.getProject.mockRejectedValue(new HttpError('Not found', 404));

      await mount();

      await waitFor(() => expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]));
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
    });

    it('makes the panel forget the project it was opened for', async () => {
      const user = userEvent.setup();
      let rejectProject: (error: Error) => void = () => {};
      mockApi.getProject.mockReturnValue(
        new Promise((_resolve, reject) => {
          rejectProject = reject;
        })
      );

      renderWithPanel();
      await user.click(await screen.findByRole('button', { name: /open panel/i }));
      expect(screen.getByLabelText('panel project')).toHaveTextContent('project-1');
      rejectProject(new HttpError('Not found', 404));

      await waitFor(() => expect(screen.getByLabelText('panel project')).toHaveTextContent('none'));
    });

    it('forgets once per failure, so a conversation started afterwards is kept', async () => {
      const user = userEvent.setup();
      mockApi.getProject.mockRejectedValue(new HttpError('Not found', 404));

      renderWithPanel();
      await waitFor(() => expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]));
      window.sessionStorage.setItem(OWN, '[]');
      // Opening the panel changes the forget callback the page holds.
      await user.click(await screen.findByRole('button', { name: /open panel/i }));

      expect(screen.getByLabelText('panel project')).toHaveTextContent('project-1');
      expect(storedKeys()).toContain(OWN);
    });

    it('does not forget again, when the page is opened anew, a 404 that a refetch had met', async () => {
      const user = userEvent.setup();
      mockApi.getProject
        .mockResolvedValueOnce(createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' }))
        .mockRejectedValue(new HttpError('Not found', 404));
      // A failed leave refetches the project, which is how the page learns the access is gone.
      mockApi.leaveProject.mockRejectedValue(new HttpError('Bad request', 400));
      // Stands for going to another page and back: the query cache, with its 404, stays. Clicked
      // through fireEvent, since the leave dialog is still open after the refused leave.
      const Page = () => {
        const [open, setOpen] = useState(true);
        return (
          <>
            <button onClick={() => setOpen((shown) => !shown)}>toggle page</button>
            {open && <ProjectDetail />}
          </>
        );
      };
      render(
        <AssistantUIProvider>
          <Page />
        </AssistantUIProvider>
      );
      await leave(user);
      await waitFor(() => expect(storedKeys()).not.toContain(OWN));
      const requests = mockApi.getProject.mock.calls.length;
      fireEvent.click(screen.getByText('toggle page'));
      window.sessionStorage.setItem(OWN, '[]');
      mockApi.getProject.mockReturnValue(new Promise(() => {}));

      fireEvent.click(screen.getByText('toggle page'));

      await waitFor(() => expect(mockApi.getProject.mock.calls.length).toBeGreaterThan(requests));
      expect(storedKeys()).toContain(OWN);
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
    });

    it.each([500, 401, 403])('keeps the history when the project answers %i', async (status) => {
      mockApi.getProject.mockRejectedValue(new HttpError('Failed', status));

      await mount();

      await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/projects'));
      expect(storedKeys()).toEqual(ALL_KEYS);
    });

    it('keeps the history when the request fails without a status', async () => {
      mockApi.getProject.mockRejectedValue(new TypeError('Failed to fetch'));

      await mount();

      await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/projects'));
      expect(storedKeys()).toEqual(ALL_KEYS);
    });

    it('keeps the history while the project loads and after it loaded', async () => {
      mockApi.getProject.mockResolvedValue(
        createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' })
      );

      renderWithPanel();

      await screen.findByRole('button', { name: /^leave project$/i });
      expect(storedKeys()).toEqual(ALL_KEYS);
    });

    it('removes the history when a refetch of the open page fails with 404', async () => {
      mockApi.getProject
        .mockResolvedValueOnce(createProjectWithRole({ id: 'project-1', name: 'Test Project', role: 'expert' }))
        .mockRejectedValue(new HttpError('Not found', 404));
      // A failed leave refetches the project, which is how the page learns the access is gone.
      mockApi.leaveProject.mockRejectedValue(new HttpError('Bad request', 400));

      renderWithPanel();
      await leave(userEvent.setup());

      await waitFor(() => expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]));
      expect(mockNavigate).not.toHaveBeenCalled();
    });
  });
});

describe('ProjectDetail - focus after saving an opinion', () => {
  const saved = (peak: number) =>
    createOpinion({ user_id: 'user-1', position: 'Manager', lower_bound: 20, peak, upper_bound: 80 });

  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
    mockApi.createOrUpdateOpinion.mockResolvedValue(undefined);
  });

  /** Presses the button by Enter, then lets the save and only after it the fresh opinions through. */
  const saveWith = async (user: User, button: HTMLElement, opinions: unknown[]) => {
    const save = deferred<void>();
    const refetch = deferred<unknown[]>();
    mockApi.createOrUpdateOpinion.mockReturnValue(save.promise);
    mockApi.getOpinions.mockReturnValue(refetch.promise);
    await press(user, button);
    await waitFor(() => expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledTimes(1));
    await act(async () => save.resolve());
    await act(async () => refetch.resolve(opinions));
  };

  const expectOffAndFocused = async (user: User) => {
    const button = await screen.findByRole('button', { name: 'Update Opinion' });
    await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'));
    expect(button).toBeEnabled();
    expect(button).toHaveFocus();
    expect(screen.getByText('No changes to save')).toBeInTheDocument();

    await user.keyboard('{Enter}');

    expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledTimes(1);
  };

  it('keeps the focus on the button after the first save', async () => {
    const user = userEvent.setup();
    render(<ProjectDetail />);
    const button = await screen.findByRole('button', { name: 'Save Opinion' });
    await user.type(screen.getByLabelText('Position'), 'Manager');
    await user.type(screen.getByLabelText('Lowest'), '20');
    await user.type(screen.getByLabelText('Best guess'), '50');
    await user.type(screen.getByLabelText('Highest'), '80');

    await saveWith(user, button, [saved(50)]);

    await expectOffAndFocused(user);
  });

  it('keeps the focus on the button after an update', async () => {
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([saved(50)]);
    render(<ProjectDetail />);
    const button = await screen.findByRole('button', { name: 'Update Opinion' });
    const peak = screen.getByLabelText('Best guess');
    await user.clear(peak);
    await user.type(peak, '60');

    await saveWith(user, button, [saved(60)]);

    await expectOffAndFocused(user);
  });

  it('sends nothing on Enter in a field while nothing has changed', async () => {
    const user = userEvent.setup();
    mockApi.getOpinions.mockResolvedValue([saved(50)]);
    render(<ProjectDetail />);
    await screen.findByRole('button', { name: 'Update Opinion' });

    await user.type(screen.getByLabelText('Best guess'), '{Enter}');

    expect(mockApi.createOrUpdateOpinion).not.toHaveBeenCalled();
  });
});

describe('ProjectDetail - focus after handing over the organizer role', () => {
  const john = createMember({ user_id: 'user-1', first_name: 'John', last_name: 'Doe', role: 'admin' });
  const jane = createMember({ user_id: 'user-2', first_name: 'Jane', last_name: 'Smith', role: 'expert' });

  beforeEach(() => {
    vi.clearAllMocks();
    defaultSetup();
    mockApi.getMembers.mockResolvedValue([john, jane]);
    mockApi.transferOwnership.mockResolvedValue(undefined);
  });

  it('moves the focus to the name of the new organizer, whose crown button leaves', async () => {
    const user = userEvent.setup();
    const { project } = defaultSetup();
    mockApi.getMembers.mockResolvedValue([john, jane]);
    render(<ProjectDetail />);
    await press(user, await screen.findByRole('button', { name: 'Make Jane Smith the organizer' }));
    const question = await screen.findByRole('alertdialog');
    const members = deferred<unknown[]>();
    mockApi.getMembers.mockReturnValue(members.promise);
    mockApi.getProject.mockResolvedValue({ ...project, role: 'expert' });

    await press(user, within(question).getByRole('button', { name: 'Make organizer' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    const target = screen.getByRole('button', { name: 'Jane Smith' });
    await waitFor(() => expect(target).toHaveFocus());
    await act(async () =>
      members.resolve([
        { ...john, role: 'expert' },
        { ...jane, role: 'admin' },
      ]),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Make Jane Smith the organizer' }),
      ).not.toBeInTheDocument(),
    );
    expect(target).toHaveFocus();
  });
});
