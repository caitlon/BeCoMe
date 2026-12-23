import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { LazyChunk, settleImports } from '@tests/support/lazy-chunk';
import { render } from '@tests/utils';

const mockOpenAssistant = vi.fn();
let triggerFails = false;

vi.mock('@/contexts/AuthContext', () => ({
  registerSignOutListener: () => () => {},
  registerSignInListener: () => () => {},
  useAuth: () => ({
    user: { id: 'u1', email: 'a@b.com', first_name: 'A', last_name: 'B', photo_url: null, created_at: '2025-01-01T00:00:00Z' },
    isAuthenticated: true,
    logout: vi.fn(),
  }),
}));

// Static, not per-test: only the env var varies below, and both cases want
// the backend to look available once (if ever) the trigger chunk loads.
vi.mock('@/contexts/AssistantUIContext', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/contexts/AssistantUIContext')>()),
  useAssistantUI: () => {
    if (triggerFails) throw new Error('trigger failed');
    return {
      isAvailable: true, isOpen: false, projectId: null,
      setAvailable: vi.fn(), setPageProjectId: vi.fn(), openAssistant: mockOpenAssistant, closeAssistant: vi.fn(),
    };
  },
}));

describe('Navbar assistant trigger (real slot + lazy chunk)', () => {
  let triggersChunk: LazyChunk;

  beforeEach(() => {
    vi.resetModules();
    mockOpenAssistant.mockReset();
    triggerFails = false;
    triggersChunk = new LazyChunk();
    vi.doMock('@/components/assistant/triggers', triggersChunk.track((importOriginal) => importOriginal()));
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('renders no trigger in a build without the flag', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', '');
    const { Navbar: FreshNavbar } = await import('@/components/layout/Navbar');

    render(<FreshNavbar />);
    await settleImports();

    expect(triggersChunk.loads).toBe(0);
    expect(screen.queryByRole('button', { name: 'Assistant' })).not.toBeInTheDocument();
  });

  it('renders the trigger in both button groups once the lazy chunk resolves in a build with the flag', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    const { Navbar: FreshNavbar } = await import('@/components/layout/Navbar');
    const user = userEvent.setup();

    render(<FreshNavbar />);
    await triggersChunk.settle();
    const buttons = screen.getAllByRole('button', { name: 'Assistant' });
    await user.click(buttons[0]);

    expect(buttons).toHaveLength(2);
    expect(mockOpenAssistant).toHaveBeenCalledWith();
  });

  it('tries a trigger that failed again on the next page', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    triggerFails = true;
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { Navbar: FreshNavbar } = await import('@/components/layout/Navbar');
    const user = userEvent.setup();
    render(<FreshNavbar />);
    await triggersChunk.settle();
    expect(screen.queryByRole('button', { name: 'Assistant' })).not.toBeInTheDocument();

    triggerFails = false;
    await user.click(screen.getByRole('link', { name: 'About' }));

    expect(screen.getAllByRole('button', { name: 'Assistant' })).toHaveLength(2);
    expect(consoleError).toHaveBeenCalledWith('[ERROR] React rendering error', expect.objectContaining({ error: 'trigger failed' }));
    consoleError.mockRestore();
  });

  it('loads a chunk that failed again on the next page, for both button groups at once', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    let chunkGone = true;
    triggersChunk = new LazyChunk();
    vi.doMock('@/components/assistant/triggers', triggersChunk.track((importOriginal) => {
      if (chunkGone) throw new Error('chunk gone');
      return importOriginal();
    }));
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { Navbar: FreshNavbar } = await import('@/components/layout/Navbar');
    const user = userEvent.setup();
    render(<FreshNavbar />);
    await triggersChunk.settle();
    expect(screen.queryByRole('button', { name: 'Assistant' })).not.toBeInTheDocument();
    expect(consoleError).toHaveBeenCalledExactlyOnceWith('[ERROR] Assistant buttons failed to load', expect.anything());

    chunkGone = false;
    await user.click(screen.getByRole('link', { name: 'About' }));
    await triggersChunk.settle();

    expect(screen.getAllByRole('button', { name: 'Assistant' })).toHaveLength(2);
    expect(triggersChunk.loads).toBe(2);
    consoleError.mockRestore();
  });

  it('puts the trigger immediately before the language switcher in each group', async () => {
    vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
    const { Navbar: FreshNavbar } = await import('@/components/layout/Navbar');

    render(<FreshNavbar />);
    await triggersChunk.settle();
    const buttons = screen.getAllByRole('button', { name: 'Assistant' });

    for (const button of buttons) {
      expect(button.nextElementSibling).toHaveTextContent(/^EN$/);
    }
  });
});
