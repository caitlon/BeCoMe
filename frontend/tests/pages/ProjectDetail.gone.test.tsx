import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router';
import { render, framerMotionMock } from '@tests/utils';
import ProjectDetail from '@/pages/ProjectDetail';
import { createQueryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';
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

function renderProjectRoute() {
  const queryClient = createQueryClient();
  render(
    <Routes>
      <Route path="/projects/:id" element={<ProjectDetail />} />
      <Route path="/projects" element={<p>projects list</p>} />
    </Routes>,
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={['/projects/project-1']}>{children}</MemoryRouter>
        </QueryClientProvider>
      ),
    },
  );
  return queryClient;
}

describe('ProjectDetail - a project that is gone', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getProject.mockResolvedValue(createProjectWithRole({ id: 'project-1', role: 'admin' }));
    mockApi.getOpinions.mockResolvedValue([]);
    mockApi.getResult.mockResolvedValue(null);
    mockApi.getMembers.mockResolvedValue([]);
    mockApi.getProjectInvitations.mockResolvedValue([]);
  });

  it.each([
    ['deleting', 'admin', /^delete$/i, /delete/i, 'deleteProject'],
    ['leaving', 'expert', /^leave project$/i, /^leave project$/i, 'leaveProject'],
  ] as const)('asks nothing more about the project after %s it', async (_action, role, open, confirm, write) => {
    const user = userEvent.setup();
    mockApi.getProject.mockResolvedValue(createProjectWithRole({ id: 'project-1', role }));
    mockApi[write].mockResolvedValue(undefined);
    const queryClient = renderProjectRoute();

    await user.click(await screen.findByRole('button', { name: open }));
    const dialog = await screen.findByRole('dialog');
    const readsBefore = readCounts();
    await user.click(within(dialog).getByRole('button', { name: confirm }));

    expect(await screen.findByText('projects list')).toBeInTheDocument();
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(readCounts()).toEqual(readsBefore);
    expect(queryClient.getQueryCache().findAll({ queryKey: queryKeys.project('project-1') })).toHaveLength(0);
  });

  it('keeps the cached project when deleting fails and the page is left by hand', async () => {
    const user = userEvent.setup();
    mockApi.deleteProject.mockRejectedValue(new Error('Delete failed'));
    const queryClient = renderProjectRoute();

    await user.click(await screen.findByRole('button', { name: /^delete$/i }));
    const dialog = await screen.findByRole('dialog');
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
