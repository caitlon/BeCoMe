import { describe, it, expect, vi, beforeEach, afterEach, afterAll, onTestFinished, type MockContext } from 'vitest';

// The assistant hooks are chosen when components/assistant is first imported, so the
// flag is set before any import below runs.
vi.hoisted(() => vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true'));

// The stub above must not outlive this file.
afterAll(() => {
  vi.unstubAllEnvs();
});
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { focusManager, onlineManager } from '@tanstack/react-query';
import { domAnimation, LazyMotion } from 'framer-motion';
import { render } from '@tests/utils';
import i18n from '@/i18n';
import { HttpError, NetworkError } from '@/lib/errors';
import Projects from '@/pages/Projects';
import { STORAGE_PREFIX } from '@/components/assistant/history-storage';
import { listenForProjectsLeft } from '@/components/assistant/project-left-broadcast';
import { AssistantUIProvider, useAssistantUI } from '@/contexts/AssistantUIContext';
import {
  createProjectListItem,
  createProjectWithRole,
  createInvitation,
} from '@tests/factories/project';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';
import { reconnect } from '@tests/support/reconnect';
import { setLanguage, setTimeZone } from '@tests/support/reader-settings';

// Mock api
const mockApi = {
  getProjects: vi.fn(),
  getInvitations: vi.fn(),
  acceptInvitation: vi.fn(),
  declineInvitation: vi.fn(),
  deleteProject: vi.fn(),
  createProject: vi.fn(),
};

vi.mock('@/lib/api', () => ({
  api: {
    getProjects: (params?: { limit?: number; cursor?: string }) => mockApi.getProjects(params),
    getInvitations: () => mockApi.getInvitations(),
    acceptInvitation: (id: string) => mockApi.acceptInvitation(id),
    declineInvitation: (id: string) => mockApi.declineInvitation(id),
    deleteProject: (id: string) => mockApi.deleteProject(id),
    createProject: (data: unknown) => mockApi.createProject(data),
  },
}));

// Mock useToast
const mockToast = vi.fn();
vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

/** Render Projects, wait for loading to finish, and switch to the Invitations tab. */
async function openInvitationsTab(page = <Projects />) {
  const user = userEvent.setup();
  render(page);
  await waitFor(() => {
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
  await user.click(screen.getByRole('tab', { name: /invitations/i }));
  return user;
}

/** Open the Invitations tab, then find and click a button by accessible name. */
async function clickInvitationAction(buttonName: RegExp) {
  await openInvitationsTab();
  await waitFor(() => {
    expect(screen.getByRole('button', { name: buttonName })).toBeInTheDocument();
  });
  await screen.getByRole('button', { name: buttonName }).click();
}

describe('Projects', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getProjects.mockResolvedValue([]);
    mockApi.getInvitations.mockResolvedValue([]);
  });

  describe('Loading State', () => {
    it('shows loading spinner while fetching', async () => {
      mockApi.getProjects.mockImplementation(() => new Promise(() => {}));
      mockApi.getInvitations.mockImplementation(() => new Promise(() => {}));

      render(<Projects />);

      expect(screen.getByRole('status')).toBeInTheDocument();
    });
  });

  describe('Empty State', () => {
    it('shows empty state when no projects', async () => {
      mockApi.getProjects.mockResolvedValue([]);
      mockApi.getInvitations.mockResolvedValue([]);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText(/no projects yet/i)).toBeInTheDocument();
      });
    });

    it('has create project button in empty state', async () => {
      mockApi.getProjects.mockResolvedValue([]);
      mockApi.getInvitations.mockResolvedValue([]);

      render(<Projects />);

      await waitFor(() => {
        const buttons = screen.getAllByRole('button', { name: /create.*first|new project/i });
        expect(buttons.length).toBeGreaterThan(0);
      });
    });

    it('clicking empty-state create button opens modal', async () => {
      const user = userEvent.setup();
      mockApi.getProjects.mockResolvedValue([]);
      mockApi.getInvitations.mockResolvedValue([]);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText(/no projects yet/i)).toBeInTheDocument();
      });

      const createBtn = screen.getByRole('button', { name: /create your first project/i });
      await user.click(createBtn);

      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
      });
    });
  });

  describe('Project Cards', () => {
    it('renders project cards when projects exist', async () => {
      const projects = [
        createProjectWithRole({ name: 'Project Alpha', role: 'admin' }),
        createProjectWithRole({ name: 'Project Beta', role: 'expert' }),
      ];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('Project Alpha')).toBeInTheDocument();
        expect(screen.getByText('Project Beta')).toBeInTheDocument();
      });
    });

    it('shows project description', async () => {
      const projects = [
        createProjectWithRole({ description: 'Test description here' }),
      ];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('Test description here')).toBeInTheDocument();
      });
    });

    it('shows scale information', async () => {
      const projects = [
        createProjectWithRole({ scale_min: 0, scale_max: 100, scale_unit: '%' }),
      ];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText(/0-100 %/)).toBeInTheDocument();
      });
    });

    it('shows member count', async () => {
      const projects = [
        createProjectWithRole({ member_count: 5 }),
      ];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText(/5.*expert/i)).toBeInTheDocument();
      });
    });

    it('shows admin badge for admin role', async () => {
      const projects = [createProjectWithRole({ role: 'admin' })];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText(/admin/i)).toBeInTheDocument();
      });
    });

    it('shows expert badge for expert role', async () => {
      const projects = [createProjectWithRole({ role: 'expert' })];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        // Find badge with "Expert" text (case-sensitive)
        const badges = screen.getAllByText('Expert');
        expect(badges.length).toBeGreaterThan(0);
      });
    });

    it('badges a seeded example project', async () => {
      const projects = [
        createProjectWithRole({ name: 'Flood Prevention Planning', is_example: true }),
        createProjectWithRole({ name: 'Real work' }),
      ];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getAllByText('Example')).toHaveLength(1);
      });
    });
  });

  describe('Fade-in', () => {
    const animated = <LazyMotion features={domAnimation}><Projects /></LazyMotion>;

    afterEach(() => {
      vi.restoreAllMocks();
    });

    /** Checks that each of the cards that hold these names fades by itself, and nothing above it. */
    async function expectOneFadeEach(animate: { mock: MockContext<Element['animate']> }, names: Element[]) {
      const fadesAround = (name: Element) =>
        animate.mock.calls
          .filter((_call, n) => (animate.mock.contexts[n] as Element).contains(name))
          .map(([, options]) => options);
      await waitFor(() => expect(names.map(fadesAround).flat()).toHaveLength(names.length));
      for (const name of names) {
        expect(fadesAround(name)).toEqual([
          expect.objectContaining({ delay: expect.closeTo(0), duration: 200 }),
        ]);
      }
    }

    it('shows every project card at once, without a fade of the list', async () => {
      const animate = vi.spyOn(Element.prototype, 'animate');
      mockApi.getProjects.mockResolvedValue(
        ['First', 'Second', 'Third'].map((name, n) => createProjectWithRole({ id: `p${n}`, name }))
      );

      render(animated);

      const names = await screen.findAllByRole('link', { name: /First|Second|Third/ });
      expect(names).toHaveLength(3);
      await expectOneFadeEach(animate, names);
    });

    it('shows every invitation at once, without a fade of the list', async () => {
      const animate = vi.spyOn(Element.prototype, 'animate');
      mockApi.getInvitations.mockResolvedValue(
        ['First', 'Second', 'Third'].map((name, n) => createInvitation({ id: `i${n}`, project_name: name }))
      );

      await openInvitationsTab(animated);

      const names = await screen.findAllByRole('heading', { name: /First|Second|Third/ });
      expect(names).toHaveLength(3);
      await expectOneFadeEach(animate, names);
    });
  });

  describe('Project Actions', () => {
    it('admin project has role admin badge', async () => {
      const projects = [createProjectWithRole({ name: 'Admin Project', role: 'admin' })];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('Admin Project')).toBeInTheDocument();
        // Admin badge should be visible
        expect(screen.getByText('Admin')).toBeInTheDocument();
      });
    });

    it('project card has link to project detail', async () => {
      const projects = [createProjectWithRole({ id: 'proj-123', name: 'Linked Project' })];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        const projectLink = screen.getByRole('link', { name: 'Linked Project' });
        expect(projectLink).toHaveAttribute('href', '/projects/proj-123');
      });
    });
  });

  describe('Tabs', () => {
    it('shows tabs for projects and invitations', async () => {
      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByRole('tab', { name: /my projects/i })).toBeInTheDocument();
        expect(screen.getByRole('tab', { name: /invitations/i })).toBeInTheDocument();
      });
    });

    it('shows invitation count badge when invitations exist', async () => {
      const invitations = [
        createInvitation(),
        createInvitation(),
      ];
      mockApi.getInvitations.mockResolvedValue(invitations);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('2')).toBeInTheDocument();
      });
    });

    it('switches to invitations tab', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ project_name: 'Invited Project' })]);

      await openInvitationsTab();

      await waitFor(() => {
        expect(screen.getByText('Invited Project')).toBeInTheDocument();
      });
    });
  });

  describe('Invitations', () => {
    it('shows empty state when no invitations', async () => {
      mockApi.getInvitations.mockResolvedValue([]);

      await openInvitationsTab();

      await waitFor(() => {
        expect(screen.getByText(/no pending invitations/i)).toBeInTheDocument();
      });
    });

    it('shows invitation details', async () => {
      mockApi.getInvitations.mockResolvedValue([
        createInvitation({
          project_name: 'Research Project',
          inviter_first_name: 'John',
          inviter_email: 'john@example.com',
        }),
      ]);

      await openInvitationsTab();

      await waitFor(() => {
        expect(screen.getByText('Research Project')).toBeInTheDocument();
        expect(screen.getByText(/john/i)).toBeInTheDocument();
      });
    });

    it('shows the expert count on the invitation card', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ current_experts_count: 3 })]);

      await openInvitationsTab();

      await waitFor(() => {
        expect(screen.getByText('3 experts')).toBeInTheDocument();
      });
    });

    it('renders the invited date through the shared formatDate helper', async () => {
      mockApi.getInvitations.mockResolvedValue([
        createInvitation({ invited_at: '2024-03-15T12:00:00Z' }),
      ]);

      await openInvitationsTab();

      // Spelled-out month, not a bare numeric date (AUD-031): unambiguous
      // regardless of DD/MM vs MM/DD locale conventions.
      await waitFor(() => {
        expect(screen.getByText(/Mar 15, 2024/)).toBeInTheDocument();
      });
    });

    it.each([
      ['en', /Jul 19, 2026/],
      ['cs', /19\. 7\. 2026/],
    ] as const)('shows the invited date of the reader\'s time zone in %s', async (language, shown) => {
      setTimeZone('Europe/Prague');
      mockApi.getInvitations.mockResolvedValue([
        createInvitation({ invited_at: '2026-07-18T22:30:00.123456Z' }),
      ]);

      await openInvitationsTab();
      // Switched once the tab is open, because the tab is found by its English name.
      await act(() => setLanguage(language));

      expect(await screen.findByText(shown)).toBeInTheDocument();
    });

    it('accept invitation calls API and refreshes', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-123' })]);
      mockApi.acceptInvitation.mockResolvedValue({});

      await clickInvitationAction(/accept/i);

      await waitFor(() => {
        expect(mockApi.acceptInvitation).toHaveBeenCalledWith('inv-123');
      });
    });

    it('decline invitation calls API and refreshes', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-456' })]);
      mockApi.declineInvitation.mockResolvedValue(undefined);

      await clickInvitationAction(/decline/i);

      await waitFor(() => {
        expect(mockApi.declineInvitation).toHaveBeenCalledWith('inv-456');
      });
    });
  });

  describe('Create Project', () => {
    it('opens create project modal when clicking New Project', async () => {
      const user = userEvent.setup();

      render(<Projects />);

      await waitFor(() => {
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /new project/i }));

      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
      });
    });

    it('gives focus back to New Project when the modal is closed by Escape', async () => {
      const user = userEvent.setup();
      render(<Projects />);
      await waitFor(() => {
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
      });
      const opener = screen.getByRole('button', { name: /new project/i });

      opener.focus();
      await user.keyboard('{Enter}');
      await screen.findByRole('dialog');
      await user.keyboard('{Escape}');

      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
      await waitFor(() => expect(opener).toHaveFocus());
    });
  });

  describe('Error Handling', () => {
    it('shows an inline error state when loading fails, not a toast', async () => {
      mockApi.getProjects.mockRejectedValue(new Error('Network error'));
      mockApi.getInvitations.mockRejectedValue(new Error('Network error'));

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText(/couldn't load your projects/i)).toBeInTheDocument();
      });
      expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();
      expect(mockToast).not.toHaveBeenCalled();
    });

    it('does not show the empty-state CTA when loading fails', async () => {
      mockApi.getProjects.mockRejectedValue(new Error('Network error'));
      mockApi.getInvitations.mockRejectedValue(new Error('Network error'));

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();
      });
      expect(screen.queryByText(/no projects yet/i)).not.toBeInTheDocument();
      expect(
        screen.queryByRole('button', { name: /create.*first|new project/i })
      ).not.toBeInTheDocument();
    });

    it('clicking Retry in the error state refetches projects and invitations', async () => {
      const user = userEvent.setup();
      mockApi.getProjects.mockRejectedValue(new Error('Network error'));
      mockApi.getInvitations.mockRejectedValue(new Error('Network error'));

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();
      });

      const callsBeforeRetry = mockApi.getProjects.mock.calls.length;
      await user.click(screen.getByRole('button', { name: /try again/i }));

      await waitFor(() => {
        expect(mockApi.getProjects.mock.calls.length).toBeGreaterThan(callsBeforeRetry);
      });
      expect(mockApi.getInvitations.mock.calls.length).toBeGreaterThan(1);
    });

    it('does not show a toast when accepting an invitation fails with an UnauthorizedError', async () => {
      const { UnauthorizedError } = await import('@/lib/errors');
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-401' })]);
      mockApi.acceptInvitation.mockRejectedValue(new UnauthorizedError());

      await clickInvitationAction(/accept/i);

      await waitFor(() => {
        expect(mockApi.acceptInvitation).toHaveBeenCalledWith('inv-401');
      });
      expect(mockToast).not.toHaveBeenCalledWith(
        expect.objectContaining({ variant: 'destructive' })
      );
    });

    it('shows error toast when accept invitation fails', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-err' })]);
      mockApi.acceptInvitation.mockRejectedValue(new Error('Accept failed'));

      await clickInvitationAction(/accept/i);

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({ variant: 'destructive' })
        );
      });
    });

    it.each([
      ['accept', /accept/i, 'acceptInvitation'],
      ['decline', /decline/i, 'declineInvitation'],
    ] as const)(
      'refetches the invitations after a failed %s',
      async (_action, buttonName, apiMethod) => {
        mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-stale' })]);
        mockApi[apiMethod].mockRejectedValue(
          new HttpError('Invitation not found', 404, 'invitation_not_found')
        );

        await openInvitationsTab();
        const callsBefore = mockApi.getInvitations.mock.calls.length;
        await screen.getByRole('button', { name: buttonName }).click();

        await waitFor(() => {
          expect(mockApi.getInvitations.mock.calls.length).toBeGreaterThan(callsBefore);
        });
      }
    );

    it.each([
      ['accept', /accept/i, 'acceptInvitation'],
      ['decline', /decline/i, 'declineInvitation'],
    ] as const)(
      'sends the %s at once without a network, and not again once the network is back',
      async (_action, buttonName, apiMethod) => {
        mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-offline' })]);
        mockApi[apiMethod].mockRejectedValue(new NetworkError('offline'));
        const user = await openInvitationsTab();
        onlineManager.setOnline(false);
        onTestFinished(() => onlineManager.setOnline(true));

        await user.click(screen.getByRole('button', { name: buttonName }));

        await waitFor(() =>
          expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' }))
        );
        expect(screen.getByRole('button', { name: buttonName })).toBeEnabled();
        expect(mockApi[apiMethod]).toHaveBeenCalledTimes(1);

        await reconnect();
        expect(mockApi[apiMethod]).toHaveBeenCalledTimes(1);
      }
    );

    it('shows the Czech text, not the English API detail, when the invitation is gone', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-gone' })]);
      mockApi.acceptInvitation.mockRejectedValue(
        new HttpError('Invitation not found', 404, 'invitation_not_found')
      );

      await openInvitationsTab();
      await i18n.changeLanguage('cs');
      try {
        await screen.getByRole('button', { name: 'Přijmout pozvánku' }).click();

        await waitFor(() => {
          expect(mockToast).toHaveBeenCalledWith(
            expect.objectContaining({
              description: 'Tato pozvánka už neexistuje.',
              variant: 'destructive',
            })
          );
        });
      } finally {
        await i18n.changeLanguage('en');
      }
    });

    it('shows error toast when decline invitation fails', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-err2' })]);
      mockApi.declineInvitation.mockRejectedValue(new Error('Decline failed'));

      await clickInvitationAction(/decline/i);

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({ variant: 'destructive' })
        );
      });
    });

    it('shows fallback message when accept fails with non-Error', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-str' })]);
      mockApi.acceptInvitation.mockRejectedValue('string error');

      await clickInvitationAction(/accept/i);

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            description: 'Failed to accept invitation',
            variant: 'destructive',
          })
        );
      });
    });

    it('shows fallback message when decline fails with non-Error', async () => {
      mockApi.getInvitations.mockResolvedValue([createInvitation({ id: 'inv-str2' })]);
      mockApi.declineInvitation.mockRejectedValue('string error');

      await clickInvitationAction(/decline/i);

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            description: 'Failed to decline invitation',
            variant: 'destructive',
          })
        );
      });
    });
  });

  describe('Loading State Transition', () => {
    it('hides spinner after data loads', async () => {
      mockApi.getProjects.mockResolvedValue([]);
      mockApi.getInvitations.mockResolvedValue([]);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
      });
    });
  });

  describe('Empty Description', () => {
    it('shows "No description" when project has no description', async () => {
      const projects = [
        createProjectWithRole({ description: '' }),
      ];
      mockApi.getProjects.mockResolvedValue(projects);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('No description')).toBeInTheDocument();
      });
    });
  });

  describe('Dropdown Menu', () => {
    /** Render a project with given role, wait for load, and open its dropdown. */
    async function openProjectDropdown(
      role: 'admin' | 'expert' = 'admin',
      isExample = false
    ) {
      const user = userEvent.setup();
      const project = createProjectWithRole({
        id: 'proj-dd',
        name: 'Dropdown Project',
        role,
        is_example: isExample,
      });
      mockApi.getProjects.mockResolvedValue([project]);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('Dropdown Project')).toBeInTheDocument();
      });

      const trigger = screen.getByRole('button', { name: /project options/i });
      await user.click(trigger);

      return user;
    }

    it('shows View Project link in dropdown', async () => {
      await openProjectDropdown();

      await waitFor(() => {
        expect(screen.getByRole('menuitem', { name: /view project/i })).toBeInTheDocument();
      });
    });

    it('View Project link points to project detail', async () => {
      await openProjectDropdown();

      await waitFor(() => {
        const viewLink = screen.getByRole('menuitem', { name: /view project/i });
        expect(viewLink.closest('a')).toHaveAttribute('href', '/projects/proj-dd');
      });
    });

    it('admin sees Invite Expert and Delete options', async () => {
      await openProjectDropdown('admin');

      await waitFor(() => {
        expect(screen.getByRole('menuitem', { name: /invite expert/i })).toBeInTheDocument();
        expect(screen.getByRole('menuitem', { name: /delete project/i })).toBeInTheDocument();
      });
    });

    it('expert does NOT see Invite Expert or Delete options', async () => {
      await openProjectDropdown('expert');

      await waitFor(() => {
        expect(screen.getByRole('menuitem', { name: /view project/i })).toBeInTheDocument();
      });

      expect(screen.queryByRole('menuitem', { name: /invite expert/i })).not.toBeInTheDocument();
      expect(screen.queryByRole('menuitem', { name: /delete project/i })).not.toBeInTheDocument();
    });

    it('clicking Invite Expert opens InviteExpertModal', async () => {
      const user = await openProjectDropdown('admin');

      const inviteItem = screen.getByRole('menuitem', { name: /invite expert/i });
      await user.click(inviteItem);

      await waitFor(() => {
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(screen.getByText(/invite an expert to/i)).toBeInTheDocument();
      });
    });

    it('disables Invite Expert on the example project and says why', async () => {
      const user = await openProjectDropdown('admin', true);

      const inviteItem = screen.getByRole('menuitem', { name: /invite expert/i });
      expect(inviteItem).toHaveAttribute('aria-disabled', 'true');
      expect(inviteItem).toHaveTextContent(/example project already has its thirteen experts/i);

      await user.click(inviteItem);

      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(screen.getByRole('menuitem', { name: /delete project/i })).not.toHaveAttribute(
        'aria-disabled'
      );
    });

    it('keeps Invite Expert enabled on a regular admin project', async () => {
      await openProjectDropdown('admin');

      const inviteItem = screen.getByRole('menuitem', { name: /invite expert/i });
      expect(inviteItem).not.toHaveAttribute('aria-disabled');
      expect(inviteItem).not.toHaveTextContent(/example project/i);
    });

    it('clicking Delete opens DeleteConfirmModal', async () => {
      const user = await openProjectDropdown('admin');

      const deleteItem = screen.getByRole('menuitem', { name: /delete project/i });
      await user.click(deleteItem);

      await waitFor(() => {
        expect(screen.getByRole('alertdialog')).toBeInTheDocument();
        expect(screen.getByText(/delete project\?/i)).toBeInTheDocument();
      });
    });
  });

  describe('Delete Project', () => {
    /** Set up an admin project, open its dropdown, click Delete, and return user. */
    async function openDeleteModal() {
      const user = userEvent.setup();
      const project = createProjectWithRole({
        id: 'proj-del',
        name: 'Deletable Project',
        role: 'admin',
      });
      mockApi.getProjects.mockResolvedValue([project]);

      render(<Projects />);

      await waitFor(() => {
        expect(screen.getByText('Deletable Project')).toBeInTheDocument();
      });

      const trigger = screen.getByRole('button', { name: /project options/i });
      await user.click(trigger);

      await waitFor(() => {
        expect(screen.getByRole('menuitem', { name: /delete project/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('menuitem', { name: /delete project/i }));

      await waitFor(() => {
        expect(screen.getByRole('alertdialog')).toBeInTheDocument();
      });

      return user;
    }

    it('confirming delete calls API and shows success toast', async () => {
      mockApi.deleteProject.mockResolvedValue({});
      const user = await openDeleteModal();

      const confirmBtn = screen.getByRole('button', { name: /delete project/i });
      await user.click(confirmBtn);

      await waitFor(() => {
        expect(mockApi.deleteProject).toHaveBeenCalledWith('proj-del');
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({ title: 'Project deleted' })
        );
      });
    });

    it('shows error toast when delete API fails with Error', async () => {
      mockApi.deleteProject.mockRejectedValue(new Error('Server error'));
      const user = await openDeleteModal();

      const confirmBtn = screen.getByRole('button', { name: /delete project/i });
      await user.click(confirmBtn);

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            description: 'Server error',
            variant: 'destructive',
          })
        );
      });
    });

    it('sends the deletion at once without a network, so the dialog does not wait for it', async () => {
      mockApi.deleteProject.mockRejectedValue(new NetworkError('offline'));
      const user = await openDeleteModal();
      onlineManager.setOnline(false);
      onTestFinished(() => onlineManager.setOnline(true));

      await user.click(screen.getByRole('button', { name: /delete project/i }));

      await waitFor(() =>
        expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' }))
      );
      expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled();
      expect(screen.getByRole('button', { name: /delete project/i })).toBeEnabled();
      expect(mockApi.deleteProject).toHaveBeenCalledTimes(1);

      await reconnect();
      expect(mockApi.deleteProject).toHaveBeenCalledTimes(1);
    });

    it('shows fallback message when delete API fails with non-Error', async () => {
      mockApi.deleteProject.mockRejectedValue('string error');
      const user = await openDeleteModal();

      const confirmBtn = screen.getByRole('button', { name: /delete project/i });
      await user.click(confirmBtn);

      await waitFor(() => {
        expect(mockToast).toHaveBeenCalledWith(
          expect.objectContaining({
            description: 'Failed to delete project',
            variant: 'destructive',
          })
        );
      });
    });
  });
});

describe('Projects - Pagination', () => {
  const fullPage = () =>
    Array.from({ length: 24 }, (_, i) => createProjectListItem({ name: `Project ${i + 1}` }));
  const loadMore = () => screen.queryByRole('button', { name: /load more/i });

  // The tab regaining focus, which refetches every page already loaded.
  const refetchInBackground = () =>
    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });

  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getProjects.mockReset();
    mockApi.getInvitations.mockResolvedValue([]);
  });

  afterEach(() => {
    focusManager.setFocused(undefined);
  });

  it('shows the load-more button when a full page is returned', async () => {
    mockApi.getProjects.mockResolvedValue(fullPage());

    render(<Projects />);

    expect(await screen.findByRole('button', { name: /load more/i })).toBeInTheDocument();
  });

  it.each([
    ['a short page', [createProjectListItem({ name: 'Only' })]],
    [
      'a full page without cursors, as an older API sends',
      Array.from({ length: 24 }, (_, i) =>
        createProjectWithRole({ name: i === 0 ? 'Only' : `Project ${i + 1}` })
      ),
    ],
  ])('hides the load-more button after %s', async (_case, page) => {
    mockApi.getProjects.mockResolvedValue(page);

    render(<Projects />);

    expect(await screen.findByText('Only')).toBeInTheDocument();
    expect(loadMore()).not.toBeInTheDocument();
  });

  it('asks for the next page after the cursor of the last row and appends it', async () => {
    const firstPage = fullPage();
    mockApi.getProjects
      .mockResolvedValueOnce(firstPage)
      .mockResolvedValueOnce([createProjectListItem({ name: 'Project 25' })]);

    const user = userEvent.setup();
    render(<Projects />);
    await user.click(await screen.findByRole('button', { name: /load more/i }));

    expect(await screen.findByText('Project 25')).toBeInTheDocument();
    expect(screen.getByText('Project 1')).toBeInTheDocument();
    expect(mockApi.getProjects.mock.calls).toEqual([
      [{ limit: 24, cursor: undefined }],
      [{ limit: 24, cursor: firstPage[23].cursor }],
    ]);
  });

  it('drops the button when the page after an exactly full list is empty', async () => {
    mockApi.getProjects.mockResolvedValueOnce(fullPage()).mockResolvedValueOnce([]);

    const user = userEvent.setup();
    render(<Projects />);
    await user.click(await screen.findByRole('button', { name: /load more/i }));

    await waitFor(() => expect(loadMore()).not.toBeInTheDocument());
    expect(screen.getByText('Project 24')).toBeInTheDocument();
  });

  it('refetches the second page after the cursor of the fresh first page', async () => {
    const stale = fullPage();
    const fresh = fullPage();
    const second = [createProjectListItem({ name: 'Project 25' })];
    mockApi.getProjects.mockResolvedValueOnce(stale).mockResolvedValueOnce(second);
    const user = userEvent.setup();
    render(<Projects />);
    await user.click(await screen.findByRole('button', { name: /load more/i }));
    await screen.findByText('Project 25');

    mockApi.getProjects.mockResolvedValueOnce(fresh).mockResolvedValueOnce(second);
    refetchInBackground();

    await waitFor(() => expect(mockApi.getProjects).toHaveBeenCalledTimes(4));
    expect(mockApi.getProjects).toHaveBeenLastCalledWith({ limit: 24, cursor: fresh[23].cursor });
  });

  it('disables the load-more button while the list is refetching', async () => {
    mockApi.getProjects.mockResolvedValueOnce(fullPage());
    render(<Projects />);
    const button = await screen.findByRole('button', { name: /load more/i });
    expect(button).toBeEnabled();

    mockApi.getProjects.mockImplementation(() => new Promise(() => {}));
    refetchInBackground();

    await waitFor(() => expect(button).toBeDisabled());
  });
});

describe('Projects - Create Project', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getProjects.mockResolvedValue([]);
    mockApi.getInvitations.mockResolvedValue([]);
    mockApi.createProject.mockResolvedValue({});
  });

  it('refetches the project list after creating a project', async () => {
    const user = userEvent.setup();
    render(<Projects />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /new project/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /new project/i }));
    await user.type(screen.getByLabelText(/project name/i), 'My Project');
    await user.type(screen.getByLabelText(/unit/i), '%');
    await user.click(screen.getByRole('button', { name: 'Create Project' }));

    await waitFor(() => {
      expect(mockApi.createProject).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(mockApi.getProjects).toHaveBeenCalledTimes(2);
    });
  });
});

describe('Projects - assistant history of a deleted project', () => {
  const OWN = `${STORAGE_PREFIX}:1:proj-del`;
  const OTHER_PROJECT = `${STORAGE_PREFIX}:1:proj-kept`;
  const GENERAL = `${STORAGE_PREFIX}:1:general`;
  const OTHER_USER = `${STORAGE_PREFIX}:2:proj-del`;
  const ALL_KEYS = [OWN, OTHER_PROJECT, GENERAL, OTHER_USER];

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

  const deleteFromList = async (openFor = 'proj-del') => {
    const user = userEvent.setup();
    mockApi.getProjects.mockResolvedValue([
      createProjectWithRole({ id: 'proj-del', name: 'Deletable Project', role: 'admin' }),
    ]);
    render(
      <AssistantUIProvider>
        <PanelProbe openFor={openFor} />
        <Projects />
      </AssistantUIProvider>
    );
    await screen.findByText('Deletable Project');
    await user.click(screen.getByRole('button', { name: /open panel/i }));
    await user.click(screen.getByRole('button', { name: /project options/i }));
    await user.click(await screen.findByRole('menuitem', { name: /delete project/i }));
    const dialog = await screen.findByRole('alertdialog');
    await user.click(within(dialog).getByRole('button', { name: /delete project/i }));
  };

  let stopListening: () => void;

  beforeEach(() => {
    vi.clearAllMocks();
    window.sessionStorage.clear();
    ALL_KEYS.forEach((key) => window.sessionStorage.setItem(key, '[]'));
    mockApi.getProjects.mockResolvedValue([]);
    mockApi.getInvitations.mockResolvedValue([]);
    // The tab's channel, which App.tsx keeps open.
    FakeBroadcastChannel.reset();
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    stopListening = listenForProjectsLeft(() => {});
  });

  afterEach(() => {
    stopListening();
    vi.unstubAllGlobals();
  });

  it('removes that project\'s history, whoever\'s, and keeps every other one', async () => {
    mockApi.deleteProject.mockResolvedValue({});

    await deleteFromList();

    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Project deleted' })));
    expect(storedKeys()).toEqual([OTHER_PROJECT, GENERAL]);
    expect(FakeBroadcastChannel.posted).toEqual([{ type: 'project-left', projectId: 'proj-del' }]);
  });

  it('keeps the history when deleting fails', async () => {
    mockApi.deleteProject.mockRejectedValue(new Error('Server error'));

    await deleteFromList();

    await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ variant: 'destructive' })));
    expect(storedKeys()).toEqual(ALL_KEYS);
    expect(screen.getByLabelText('panel project')).toHaveTextContent('proj-del');
    expect(FakeBroadcastChannel.posted).toEqual([]);
  });

  it('makes the panel forget the deleted project', async () => {
    mockApi.deleteProject.mockResolvedValue({});

    await deleteFromList();

    await waitFor(() => expect(screen.getByLabelText('panel project')).toHaveTextContent('none'));
  });

  it('leaves a panel that was opened for another project alone', async () => {
    mockApi.deleteProject.mockResolvedValue({});

    await deleteFromList('proj-kept');

    await waitFor(() => expect(storedKeys()).not.toContain(OWN));
    expect(screen.getByLabelText('panel project')).toHaveTextContent('proj-kept');
  });
});
