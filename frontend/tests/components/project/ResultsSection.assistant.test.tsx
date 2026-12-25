import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { LazyChunk, settleImports } from '@tests/support/lazy-chunk';
import { render, framerMotionMock } from '@tests/utils';
import { createProjectWithRole, createCalculationResult, createOpinion } from '@tests/factories/project';

vi.mock('framer-motion', () => framerMotionMock);

const mockOpenAssistant = vi.fn();

vi.mock('@/contexts/AssistantUIContext', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/contexts/AssistantUIContext')>()),
  useAssistantUI: () => ({
    isAvailable: true, isOpen: false, projectId: null,
    setAvailable: vi.fn(), setPageProjectId: vi.fn(), openAssistant: mockOpenAssistant, closeAssistant: vi.fn(),
  }),
}));

async function renderResults() {
  const { ResultsSection } = await import('@/components/project');
  // The reset of the modules took the texts with it, and no page brings them here.
  await import('@/i18n/english/projects');
  return render(
    <ResultsSection
      result={createCalculationResult()}
      project={createProjectWithRole({ id: 'project-42' })}
      showIndividual={false}
      setShowIndividual={vi.fn()}
      chart="landscape"
      setChart={vi.fn()}
      showCalculations={false}
      setShowCalculations={vi.fn()}
      opinions={[createOpinion()]}
    />
  );
}

describe('ResultsSection assistant trigger (real slot + lazy chunk)', () => {
  let triggersChunk: LazyChunk;

  beforeEach(() => {
    vi.resetModules();
    mockOpenAssistant.mockReset();
    triggersChunk = new LazyChunk();
    vi.doMock('@/components/assistant/triggers', triggersChunk.track((importOriginal) => importOriginal()));
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('renders no trigger in a build without the flag', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

    await renderResults();
    await settleImports();

    expect(triggersChunk.loads).toBe(0);
    expect(screen.queryByRole('button', { name: 'Explain this result' })).not.toBeInTheDocument();
  });

  it("opens with this project's id once the lazy chunk resolves in a build with the flag", async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    const user = userEvent.setup();

    await renderResults();
    await triggersChunk.settle();
    await user.click(screen.getByRole('button', { name: 'Explain this result' }));

    expect(mockOpenAssistant).toHaveBeenCalledWith('project-42');
  });
});
