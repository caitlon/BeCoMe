import { describe, it, expect, vi, beforeEach } from 'vitest';
import { lazy, Suspense, type ComponentType, type ReactNode } from 'react';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';
import { render, framerMotionMock } from '@tests/utils';
import ProjectDetail from '@/pages/ProjectDetail';
import { createQueryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';
import { deferred } from '@tests/support/deferred';
import { createProjectWithRole } from '@tests/factories/project';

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

const cachedForProject = (queryClient: QueryClient) =>
  queryClient.getQueryCache().findAll({ queryKey: queryKeys.project('project-1') });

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
    </>
  );
}

function renderProjectRoute(projectsList: ReactNode = <p>projects list</p>) {
  const queryClient = createQueryClient();
  render(
    <Suspense>
      <Routes>
        <Route path="/projects/:id" element={<ProjectDetail />} />
        <Route path="/projects" element={projectsList} />
      </Routes>
    </Suspense>,
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={['/projects', '/projects/project-1']} initialIndex={1}>
            <BrowserButtons />
            {children}
          </MemoryRouter>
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

const serveProject = (role: 'admin' | 'expert') =>
  mockApi.getProject.mockImplementation(async (id: string) => createProjectWithRole({ id, name: 'Doomed', role }));

/** Confirms the way out in its dialog and returns the reads made until then. */
async function confirmWayOut(open: RegExp, confirm: RegExp) {
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: open }));
  const dialog = await screen.findByRole('alertdialog');
  const readsBefore = readCounts();
  await user.click(within(dialog).getByRole('button', { name: confirm }));
  return readsBefore;
}

describe('ProjectDetail - a project that is gone', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    serveProject('admin');
    mockApi.getOpinions.mockResolvedValue([]);
    mockApi.getResult.mockResolvedValue(null);
    mockApi.getMembers.mockResolvedValue([]);
    mockApi.getProjectInvitations.mockResolvedValue([]);
  });

  // The list page arrives late, as a lazy chunk does, and the project page stays until then.
  it.each(WAYS_OUT)(
    'asks nothing more about the project after %s it',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      mockApi[write].mockResolvedValue(undefined);
      const listChunk = deferred<{ default: ComponentType }>();
      const ProjectsList = lazy(() => listChunk.promise);
      const queryClient = renderProjectRoute(<ProjectsList />);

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
    'keeps the cache of the project the page moved on to while %s the first one ran',
    async (_action, role, open, confirm, write) => {
      serveProject(role);
      const request = deferred<void>();
      mockApi[write].mockReturnValue(request.promise);
      const queryClient = renderProjectRoute();

      await confirmWayOut(open, confirm);
      fireEvent.click(screen.getByText('next project'));
      await waitFor(() => expect(queryClient.getQueryData(queryKeys.project('project-2'))).toBeDefined());

      await act(async () => request.resolve());

      expect(await screen.findByText('projects list')).toBeInTheDocument();
      await settle();
      expect(queryClient.getQueryData(queryKeys.project('project-2'))).toBeDefined();
      expect(cachedForProject(queryClient)).toHaveLength(0);
    }
  );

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
