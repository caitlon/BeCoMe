import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { ResultExportMenu } from '@/components/project';
import { createProjectWithRole } from '@tests/factories/project';
import { deferred } from '@tests/support/deferred';
import i18n from '@/i18n';
import { ThemeProvider } from '@/components/ThemeProvider';

const { mockApi, mockToast, mockDownloadBlob } = vi.hoisted(() => ({
  mockApi: {
    exportProjectResult: vi.fn(),
  },
  mockToast: vi.fn(),
  mockDownloadBlob: vi.fn(),
}));

vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    api: mockApi,
    HttpError: actual.HttpError,
  };
});

vi.mock('@/lib/download', () => ({
  downloadBlob: mockDownloadBlob,
  downloadJson: vi.fn(),
}));

vi.mock('@/hooks/use-toast', () => ({
  useToast: () => ({ toast: mockToast }),
}));

const setup = () => createProjectWithRole({ id: 'project-1', name: 'Test Project' });

describe('ResultExportMenu', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders the export dropdown trigger', () => {
    const project = setup();

    render(<ResultExportMenu project={project} />);

    expect(screen.getByRole('button', { name: /export/i })).toBeInTheDocument();
  });

  it('exports the result as PDF and downloads the file', async () => {
    const user = userEvent.setup();
    const project = setup();
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['pdf'], { type: 'application/pdf' }));

    render(<ResultExportMenu project={project} />);

    await user.click(screen.getByRole('button', { name: /export/i }));
    const pdfItem = await screen.findByRole('menuitem', { name: /pdf report/i });
    await user.click(pdfItem);

    expect(mockApi.exportProjectResult).toHaveBeenCalledWith('project-1', 'pdf', 'en', 'light');
    expect(mockDownloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'test-project-results.pdf');
    expect(mockToast).toHaveBeenCalledWith({ title: 'Export downloaded' });
  });

  it('exports the result as CSV and downloads the file', async () => {
    const user = userEvent.setup();
    const project = setup();
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['csv'], { type: 'text/csv' }));

    render(<ResultExportMenu project={project} />);

    await user.click(screen.getByRole('button', { name: /export/i }));
    const csvItem = await screen.findByRole('menuitem', { name: /csv data/i });
    await user.click(csvItem);

    expect(mockApi.exportProjectResult).toHaveBeenCalledWith('project-1', 'csv', 'en', 'light');
    expect(mockDownloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'test-project-results.csv');
    expect(mockToast).toHaveBeenCalledWith({ title: 'Export downloaded' });
  });

  it('exports in the theme the reader is looking at', async () => {
    // The report is meant to be a printed copy of the page, so it follows the
    // resolved theme rather than a server-side guess about the reader's OS.
    const user = userEvent.setup();
    const project = setup();
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['pdf'], { type: 'application/pdf' }));

    render(
      <ThemeProvider defaultTheme="dark">
        <ResultExportMenu project={project} />
      </ThemeProvider>
    );
    await user.click(screen.getByRole('button', { name: /export/i }));
    await user.click(await screen.findByText(/PDF/i));

    expect(mockApi.exportProjectResult).toHaveBeenCalledWith('project-1', 'pdf', 'en', 'dark');
  });

  it('shows an error toast when the export fails with an Error', async () => {
    const user = userEvent.setup();
    const project = setup();
    mockApi.exportProjectResult.mockRejectedValue(new Error('Export boom'));

    render(<ResultExportMenu project={project} />);

    await user.click(screen.getByRole('button', { name: /export/i }));
    const csvItem = await screen.findByRole('menuitem', { name: /csv data/i });
    await user.click(csvItem);

    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Error',
        description: 'Export boom',
        variant: 'destructive',
      }),
    );
  });

  it('exports using the Czech language code when the UI language is Czech', async () => {
    const user = userEvent.setup();
    const project = setup();
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['pdf'], { type: 'application/pdf' }));

    await i18n.changeLanguage('cs');
    try {
      render(<ResultExportMenu project={project} />);

      await user.click(screen.getByRole('button', { name: /export/i }));
      const pdfItem = await screen.findByRole('menuitem', { name: /pdf/i });
      await user.click(pdfItem);

      expect(mockApi.exportProjectResult).toHaveBeenCalledWith('project-1', 'pdf', 'cs', 'light');
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('transliterates accented letters in the file name instead of dropping them', async () => {
    const user = userEvent.setup();
    const project = createProjectWithRole({
      id: 'project-1',
      name: 'Protipovodňová opatření \u2013 Opava 2027',
    });
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['csv'], { type: 'text/csv' }));

    render(<ResultExportMenu project={project} />);

    await user.click(screen.getByRole('button', { name: /export/i }));
    const csvItem = await screen.findByRole('menuitem', { name: /csv data/i });
    await user.click(csvItem);

    expect(mockDownloadBlob).toHaveBeenCalledWith(
      expect.any(Blob),
      'protipovodnova-opatreni-opava-2027-results.csv'
    );
  });

  it('falls back to a generic filename when the project name has no alphanumeric characters', async () => {
    const user = userEvent.setup();
    const project = createProjectWithRole({ id: 'project-1', name: '!!!' });
    mockApi.exportProjectResult.mockResolvedValue(new Blob(['pdf'], { type: 'application/pdf' }));

    render(<ResultExportMenu project={project} />);

    await user.click(screen.getByRole('button', { name: /export/i }));
    const pdfItem = await screen.findByRole('menuitem', { name: /pdf report/i });
    await user.click(pdfItem);

    expect(mockDownloadBlob).toHaveBeenCalledWith(expect.any(Blob), 'project-results.pdf');
  });

  it('shows a generic error message when the export rejects with a non-Error value', async () => {
    const user = userEvent.setup();
    const project = setup();
    mockApi.exportProjectResult.mockRejectedValue('boom');

    render(<ResultExportMenu project={project} />);

    await user.click(screen.getByRole('button', { name: /export/i }));
    const pdfItem = await screen.findByRole('menuitem', { name: /pdf report/i });
    await user.click(pdfItem);

    expect(mockToast).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Error',
        description: 'Failed to export results',
        variant: 'destructive',
      }),
    );
  });
});

describe('ResultExportMenu - focus while exporting', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each([
    ['a PDF export', 'succeeds', /pdf report/i],
    ['a CSV export', 'succeeds', /csv data/i],
    ['a PDF export', 'fails', /pdf report/i],
    ['a CSV export', 'fails', /csv data/i],
  ])('keeps the focus on the button through %s that %s', async (_format, outcome, item) => {
    const user = userEvent.setup();
    const sent = deferred<Blob>();
    mockApi.exportProjectResult.mockReturnValue(sent.promise);
    render(<ResultExportMenu project={setup()} />);
    const button = screen.getByRole('button', { name: /export/i });

    button.focus();
    await user.keyboard('{Enter}');
    (await screen.findByRole('menuitem', { name: item })).focus();
    await user.keyboard('{Enter}');

    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    await waitFor(() => expect(button).toHaveFocus());
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toBeEnabled();

    await user.keyboard('{Enter}');
    await user.keyboard('{ArrowDown}');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(mockApi.exportProjectResult).toHaveBeenCalledTimes(1);

    await act(async () =>
      outcome === 'succeeds' ? sent.resolve(new Blob(['file'])) : sent.reject(new Error('boom')),
    );

    expect(button).not.toHaveAttribute('aria-disabled');
    expect(button).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('menu')).toBeInTheDocument();
  });
});
