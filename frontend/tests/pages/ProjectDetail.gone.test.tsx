import { describe, it, expect, vi, beforeEach, onTestFinished } from 'vitest';
import { lazy, Suspense, type ComponentType, type ReactNode } from 'react';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { BrowserRouter, Route, Routes, useNavigate } from 'react-router';
import { render, framerMotionMock } from '@tests/utils';
import { Toaster } from '@/components/ui/toaster';
import ProjectDetail from '@/pages/ProjectDetail';
import Projects from '@/pages/Projects';
import { createQueryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';
import { deferred } from '@tests/support/deferred';
import { createOpinion, createProjectWithRole } from '@tests/factories/project';

// The router and the toasts are the real ones here: a toast renders the page again while it
// is still on screen, and only a change of route takes the page away.

const { mockApi } = vi.hoisted(() => ({
  mockApi: {
    getProject: vi.fn(),
    getOpinions: vi.fn(),
    getResult: vi.fn(),
    getMembers: vi.fn(),
    getProjectInvitations: vi.fn(),
    deleteProject: vi.fn(),
    leaveProject: vi.fn(),
    createOrUpdateOpinion: vi.fn(),
    getProjects: vi.fn(),
    getInvitations: vi.fn(),
  },
}));

vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    api: mockApi,
    HttpError: actual.HttpError,
  };
});

vi.mock('@/contexts/AuthContext', async () =>
  (await import('@tests/utils')).authenticatedAuthMock((await import('@tests/factories/user')).createUser({ id: 'user-1' }))
);

vi.mock('@/hooks/use-media-query', () => ({
  useMediaQuery: () => true,
}));

vi.mock('framer-motion', () => framerMotionMock);

const PROJECT_READS = ['getProject', 'getOpinions', 'getResult', 'getMembers', 'getProjectInvitations'] as const;
const readCounts = () => PROJECT_READS.map((read) => mockApi[read].mock.calls.length);

const cachedForProject = (queryClient: QueryClient, id = 'project-1') =>
  queryClient.getQueryCache().findAll({ queryKey: queryKeys.project(id) });

const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 0)));

// Stands for the browser's own ways around. An open dialog keeps userEvent from reaching them.
function BrowserButtons() {
  const navigate = useNavigate();
  return (
    <>
      <button type="button" onClick={() => navigate(-1)}>
        browser back
      </button>
      <button type="button" onClick={() => navigate(1)}>
        browser forward
      </button>
      <button type="button" onClick={() => navigate('/projects/project-2')}>
        next project
      </button>
      <button type="button" onClick={() => navigate('/profile')}>
        profile
      </button>
    </>
  );
}

function renderProjectRoute({
  list = <p>projects list</p>,
  profile = <p>profile page</p>,
  address = '/projects/project-1',
}: { list?: ReactNode; profile?: ReactNode; address?: string } = {}) {
  const queryClient = createQueryClient();
  // The browser's own router and history: only they say where a person is while a page loads.
  window.history.pushState(null, '', '/projects');
  window.history.pushState(null, '', address);
  render(
    <Suspense>
      <Routes>
        <Route path="/projects/:id" element={<ProjectDetail />} />
        <Route path="/projects" element={list} />
        <Route path="/profile" element={profile} />
      </Routes>
    </Suspense>,
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <Toaster />
            <BrowserButtons />
            {children}
          </BrowserRouter>
        </QueryClientProvider>
      ),
    },
  );
  return queryClient;
}

const WAYS_OUT = [
  ['deleting', 'admin', /^delete$/i, /delete/i, 'deleteProject'],
  ['leaving', 'expert', /^leave project$/i, /^leave project$/i, 'leaveProject'],
] as const;

const NAMES: Record<string, string> = { 'project-1': 'Doomed', 'project-2': 'Kept' };

const serveProject = (role: 'admin' | 'expert') =>
  mockApi.getProject.mockImplementation(async (id: string) => createProjectWithRole({ id, name: NAMES[id], role }));

/** Confirms the way out in its dialog and returns the reads made until then. */
async function confirmWayOut(open: RegExp, confirm: RegExp) {
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: open }));
  const dialog = await screen.findByRole('alertdialog');
  const readsBefore = readCounts();
  await user.click(within(dialog).getByRole('button', { name: confirm }));
  return readsBefore;
}

beforeEach(() => {
  vi.clearAllMocks();
  serveProject('admin');
  mockApi.getOpinions.mockResolvedValue([]);
  mockApi.getResult.mockResolvedValue(null);
  mockApi.getMembers.mockResolvedValue([]);
  mockApi.getProjectInvitations.mockResolvedValue([]);
  mockApi.getProjects.mockResolvedValue([]);
  mockApi.getInvitations.mockResolvedValue([]);
});

/** A page whose code has not come yet, so that the one before it stays on screen. */
function latePage(text: string) {
  const chunk = deferred<{ default: ComponentType }>();
  const Late = lazy(() => chunk.promise);
  return { page: <Late />, arrive: () => act(async () => chunk.resolve({ default: () => <p>{text}</p> })) };
}

describe('ProjectDetail - a project that is gone', () => {

  // The list page arrives late, as a lazy chunk does, and the project page stays until then.
  it.each(WAYS_OUT)(
    'asks nothing more about the project after %s it',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      mockApi[write].mockResolvedValue(undefined);
      const listChunk = deferred<{ default: ComponentType }>();
      const ProjectsList = lazy(() => listChunk.promise);
      const queryClient = renderProjectRoute({ list: <ProjectsList /> });

      const readsBefore = await confirmWayOut(open, confirm);
      await settle();

      expect(screen.getByRole('heading', { name: 'Doomed', hidden: true })).toBeInTheDocument();
      expect(readCounts()).toEqual(readsBefore);

      await act(async () => listChunk.resolve({ default: () => <p>projects list</p> }));

      expect(await screen.findByText('projects list')).toBeInTheDocument();
      await settle();
      expect(readCounts()).toEqual(readsBefore);
      expect(cachedForProject(queryClient)).toHaveLength(0);
    }
  );

  it.each(WAYS_OUT)(
    'keeps nothing of the project when the page was left while %s it ran',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const queryClient = renderProjectRoute();

      const readsBefore = await confirmWayOut(open, confirm);
      expect(mockApi[write]).toHaveBeenCalledWith('project-1');
      fireEvent.click(screen.getByText('browser back'));
      expect(await screen.findByText('projects list')).toBeInTheDocument();
      expect(cachedForProject(queryClient)).not.toHaveLength(0);

      await act(async () => request.resolve());
      await settle();

      expect(cachedForProject(queryClient)).toHaveLength(0);
      expect(readCounts()).toEqual(readsBefore);
    }
  );

  it.each(WAYS_OUT)(
    'keeps nothing of the project when its page was opened again while %s it ran',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const queryClient = renderProjectRoute();

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('browser back'));
      expect(await screen.findByText('projects list')).toBeInTheDocument();
      fireEvent.click(screen.getByText('browser forward'));
      expect(await screen.findByRole('heading', { name: 'Doomed' })).toBeInTheDocument();
      await settle();
      const readsBefore = readCounts();

      await act(async () => request.resolve());

      expect(await screen.findByText('projects list')).toBeInTheDocument();
      await settle();
      expect(cachedForProject(queryClient)).toHaveLength(0);
      expect(readCounts()).toEqual(readsBefore);
    }
  );

  it.each(WAYS_OUT)(
    'stays with the project the person moved on to while %s the first one ran',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const queryClient = renderProjectRoute();

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('next project'));
      expect(await screen.findByRole('heading', { name: 'Kept' })).toBeInTheDocument();
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
      await settle();
      const readsBefore = readCounts();

      await act(async () => request.resolve());
      await settle();

      expect(window.location.pathname).toBe('/projects/project-2');
      expect(screen.getByRole('heading', { name: 'Kept' })).toBeInTheDocument();
      expect(readCounts()).toEqual(readsBefore);
      expect(cachedForProject(queryClient, 'project-2')).not.toHaveLength(0);
      expect(cachedForProject(queryClient)).toHaveLength(0);
    }
  );

  it.each(WAYS_OUT)(
    'leaves the person on the profile they went to while %s the project ran',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const queryClient = renderProjectRoute();

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('profile', { selector: 'button' }));
      expect(await screen.findByText('profile page')).toBeInTheDocument();

      await act(async () => request.resolve());
      await settle();

      expect(screen.getByText('profile page')).toBeInTheDocument();
      expect(window.location.pathname).toBe('/profile');
      expect(cachedForProject(queryClient)).toHaveLength(0);
    }
  );

  it.each(WAYS_OUT)(
    'lets the profile load when %s the project ends before it has come',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const { page, arrive } = latePage('profile page');
      const queryClient = renderProjectRoute({ profile: page });

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('profile', { selector: 'button' }));
      await act(async () => request.resolve());
      expect(screen.getByRole('heading', { name: 'Doomed', hidden: true })).toBeInTheDocument();
      await arrive();

      expect(await screen.findByText('profile page')).toBeInTheDocument();
      expect(window.location.pathname).toBe('/profile');
      expect(cachedForProject(queryClient)).toHaveLength(0);
    }
  );

  it.each(WAYS_OUT)(
    'opens the list when Back returns to a project that %s it has ended',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const { page } = latePage('profile page');
      const queryClient = renderProjectRoute({ profile: page });

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('profile', { selector: 'button' }));
      await act(async () => request.resolve());
      expect(window.location.pathname).toBe('/profile');
      fireEvent.click(screen.getByText('browser back'));

      expect(await screen.findByText('projects list')).toBeInTheDocument();
      expect(window.location.pathname).toBe('/projects');
      expect(cachedForProject(queryClient)).toHaveLength(0);
    }
  );

  it.each(WAYS_OUT)(
    'opens the list when Back returns to a project opened again while %s it ran',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const { page } = latePage('profile page');
      renderProjectRoute({ profile: page });

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('browser back'));
      expect(await screen.findByText('projects list')).toBeInTheDocument();
      fireEvent.click(screen.getByText('browser forward'));
      expect(await screen.findByRole('heading', { name: 'Doomed' })).toBeInTheDocument();
      fireEvent.click(screen.getByText('profile', { selector: 'button' }));
      await act(async () => request.resolve());
      expect(window.location.pathname).toBe('/profile');
      fireEvent.click(screen.getByText('browser back'));

      expect(await screen.findByText('projects list')).toBeInTheDocument();
    }
  );

  it('stays with a project that is not gone when Back returns to it', async () => {
    const { page } = latePage('profile page');
    renderProjectRoute({ profile: page });
    await screen.findByRole('heading', { name: 'Doomed' });

    fireEvent.click(screen.getByText('profile', { selector: 'button' }));
    fireEvent.click(screen.getByText('browser back'));
    await waitFor(() => expect(window.location.pathname).toBe('/projects/project-1'));
    await settle();

    expect(window.location.pathname).toBe('/projects/project-1');
    expect(screen.getByRole('heading', { name: 'Doomed' })).toBeInTheDocument();
  });

  it.each(WAYS_OUT)(
    'opens the list after %s a project whose address has capitals',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      mockApi[write].mockResolvedValue(undefined);
      renderProjectRoute({ address: '/projects/PROJECT-1' });

      await confirmWayOut(open, confirm);

      expect(await screen.findByText('projects list')).toBeInTheDocument();
      expect(mockApi[write]).toHaveBeenCalledWith('project-1');
    }
  );

  it('keeps nothing of a visited project that is deleted from the list', async () => {
    const user = userEvent.setup();
    mockApi.getProjects.mockResolvedValueOnce([
      createProjectWithRole({ id: 'project-1', name: 'Doomed', role: 'admin' }),
    ]);
    mockApi.deleteProject.mockResolvedValue(undefined);
    const queryClient = renderProjectRoute({ list: <Projects /> });
    expect(await screen.findByRole('heading', { name: 'Doomed' })).toBeInTheDocument();
    await settle();
    fireEvent.click(screen.getByText('browser back'));
    await user.click(await screen.findByRole('button', { name: /project options/i }));
    expect(cachedForProject(queryClient)).toHaveLength(PROJECT_READS.length);

    await user.click(await screen.findByRole('menuitem', { name: /delete project/i }));
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /delete project/i }));

    await waitFor(() => expect(mockApi.getProjects).toHaveBeenCalledTimes(2));
    expect(cachedForProject(queryClient)).toHaveLength(0);
  });

  it('keeps the cached project when deleting fails and the page is left by hand', async () => {
    const user = userEvent.setup();
    mockApi.deleteProject.mockRejectedValue(new Error('Delete failed'));
    const queryClient = renderProjectRoute();

    await user.click(await screen.findByRole('button', { name: /^delete$/i }));
    const dialog = await screen.findByRole('alertdialog');
    await user.click(within(dialog).getByRole('button', { name: /delete/i }));
    const cancel = within(dialog).getByRole('button', { name: /cancel/i });
    await waitFor(() => expect(cancel).toBeEnabled());
    expect(mockApi.deleteProject).toHaveBeenCalledWith('project-1');
    await user.click(cancel);
    await user.click(await screen.findByRole('link', { name: /projects/i }));

    expect(await screen.findByText('projects list')).toBeInTheDocument();
    expect(queryClient.getQueryData(queryKeys.project('project-1'))).toBeDefined();
  });
});

describe('ProjectDetail - an opinion saved on the way to another page', () => {
  const FIELDS = ['Position', 'Lowest', 'Best guess', 'Highest'];
  const values = () => FIELDS.map((label) => screen.getByLabelText<HTMLInputElement>(label).value);

  const typeOpinion = async (user: ReturnType<typeof userEvent.setup>) => {
    await screen.findByRole('button', { name: 'Save Opinion' });
    for (const [i, text] of ['Manager', '20', '50', '80'].entries()) {
      await user.type(screen.getByLabelText(FIELDS[i]), text);
    }
  };

  it('starts the form of the next project from the opinion given there', async () => {
    mockApi.getOpinions.mockImplementation(async (id: string) =>
      id === 'project-2'
        ? [createOpinion({ user_id: 'user-1', position: 'Analyst', lower_bound: 1, peak: 2, upper_bound: 3 })]
        : [],
    );
    renderProjectRoute();
    await typeOpinion(userEvent.setup());

    fireEvent.click(screen.getByText('next project'));

    expect(await screen.findByRole('button', { name: 'Update Opinion' })).toBeInTheDocument();
    expect(values()).toEqual(['Analyst', '1', '2', '3']);
  });

  it('starts it empty where no opinion was given', async () => {
    renderProjectRoute();
    await typeOpinion(userEvent.setup());

    fireEvent.click(screen.getByText('next project'));

    expect(await screen.findByRole('heading', { name: 'Kept' })).toBeInTheDocument();
    expect(values()).toEqual(['', '', '', '']);
  });

  it('has the project it was saved to read again, and not the one open by then', async () => {
    const user = userEvent.setup();
    const save = deferred<void>();
    mockApi.createOrUpdateOpinion.mockReturnValue(save.promise);
    const queryClient = renderProjectRoute();
    await typeOpinion(user);
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));
    expect(mockApi.createOrUpdateOpinion).toHaveBeenCalledWith('project-1', expect.anything());

    fireEvent.click(screen.getByText('next project'));
    expect(await screen.findByRole('heading', { name: 'Kept' })).toBeInTheDocument();
    await settle();
    const readsBefore = readCounts();
    await act(async () => save.resolve());
    await settle();

    const stale = (id: string) => cachedForProject(queryClient, id).map((query) => query.state.isInvalidated);
    expect(stale('project-1')).toEqual(PROJECT_READS.map(() => true));
    expect(stale('project-2')).toEqual(PROJECT_READS.map(() => false));
    expect(readCounts()).toEqual(readsBefore);
  });

  it('says by a toast that a save failed while the next page loads', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {});
    onTestFinished(() => logged.mockRestore());
    const user = userEvent.setup();
    const save = deferred<void>();
    mockApi.createOrUpdateOpinion.mockReturnValue(save.promise);
    const { page, arrive } = latePage('profile page');
    renderProjectRoute({ profile: page });
    await typeOpinion(user);
    await user.click(screen.getByRole('button', { name: 'Save Opinion' }));

    fireEvent.click(screen.getByText('profile', { selector: 'button' }));
    await act(async () => save.reject(new Error('refused')));
    await arrive();

    expect(await screen.findByText('profile page')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /notifications/i })).toHaveTextContent('refused');
  });
});
