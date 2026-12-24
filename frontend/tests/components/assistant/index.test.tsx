import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { LazyChunk, settleImports } from '@tests/support/lazy-chunk';
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel';

// Hoisted so the same spy survives vi.resetModules() and reaches the re-imported assistant module.
const sentry = vi.hoisted(() => ({ captureException: vi.fn() }));
vi.mock('@sentry/react', () => sentry);

// The slots import ./triggers lazily; a stand-in with a real button makes
// "the slot rendered what its chunk holds" observable instead of "did not throw".
// `threw` names the ones that reached a render that throws.
const triggers = vi.hoisted(() => ({
  throws: false,
  threw: new Set<string>(),
  failIfAsked(name: string) {
    if (!this.throws) return;
    this.threw.add(name);
    throw new Error('chunk failed');
  },
}));
vi.mock('@/components/assistant/triggers', () => ({
  HeaderTrigger: () => {
    triggers.failIfAsked('header');
    return <button type="button">header trigger</button>;
  },
  ResultTrigger: ({ projectId }: { projectId: string }) => {
    triggers.failIfAsked('result');
    return <button type="button">result trigger {projectId}</button>;
  },
}));

vi.mock('@/components/assistant/AssistantPrivacyCard', () => ({
  AssistantPrivacyCard: () => {
    triggers.failIfAsked('profile');
    return <p>privacy card</p>;
  },
}));

// Hoisted so the same spy survives vi.resetModules() and reaches the re-imported assistant module.
const signOut = vi.hoisted(() => ({ register: vi.fn(() => () => {}) }));
const signIn = vi.hoisted(() => ({ register: vi.fn(() => () => {}) }));
// The panel's own user: the forget-project hook reads it through useAuth.
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u1' } }),
  registerSignOutListener: signOut.register,
  registerSignInListener: signIn.register,
}));

describe('components/assistant build gate', () => {
  let guideChunk: LazyChunk;
  let guideFails: boolean;

  beforeEach(() => {
    triggers.throws = false;
    triggers.threw.clear();
    guideFails = false;
    sentry.captureException.mockClear();
    signOut.register.mockClear();
    signIn.register.mockClear();
    // A fresh module instance per test: every export below is computed once
    // from `enabled` at module scope, so re-reading any of them after
    // vi.stubEnv requires re-evaluating the module, exactly like
    // frontend/tests/lib/turnstile.test.ts does for VITE_TURNSTILE_SITE_KEY.
    vi.resetModules();
    guideChunk = new LazyChunk();
    vi.doMock('@/components/assistant/AssistantGuide', guideChunk.track(() => {
      if (guideFails) throw new Error('chunk failed');
      return {
        AssistantDocsSection: () => <p>docs section</p>,
        AssistantDocsNavLabel: () => <>docs nav label</>,
      };
    }));
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  describe('AssistantEntry', () => {
    it('is null when VITE_ASSISTANT_ENABLED is not set', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

      const { AssistantEntry } = await import('@/components/assistant');

      expect(AssistantEntry).toBeNull();
    });

    it('is null when VITE_ASSISTANT_ENABLED is absent from the environment altogether', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', undefined);

      const { AssistantEntry } = await import('@/components/assistant');

      expect(AssistantEntry).toBeNull();
    });

    it('is a component when VITE_ASSISTANT_ENABLED is exactly "true"', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { AssistantEntry } = await import('@/components/assistant');

      expect(AssistantEntry).not.toBeNull();
    });

    it('stays null for any value other than the literal string "true"', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'TRUE');

      const { AssistantEntry } = await import('@/components/assistant');

      expect(AssistantEntry).toBeNull();
    });

    it('loads its chunk at once and renders the panel only when the page is ready', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const rootChunk = new LazyChunk();
      vi.doMock('@/components/assistant/AssistantRoot', rootChunk.track(() => ({ default: () => <p>panel</p> })));
      const Entry = (await import('@/components/assistant')).AssistantEntry!;

      const { rerender } = render(<Entry pageReady={false} />, { wrapper: MemoryRouter });
      await rootChunk.settle();
      expect(screen.queryByText('panel')).not.toBeInTheDocument();
      rerender(<Entry pageReady />);

      expect(screen.getByText('panel')).toBeInTheDocument();
    });
  });

  describe('the sign-out listener', () => {
    it.each(['', 'TRUE', undefined])('is not registered when VITE_ASSISTANT_ENABLED is "%s"', async (value) => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', value);

      await import('@/components/assistant');

      expect(signOut.register).not.toHaveBeenCalled();
    });

    it('clears the stored conversations, registered as the module loads when enabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      await import('@/components/assistant');
      const { clearAssistantHistory } = await import('@/components/assistant/history-storage');

      expect(signOut.register).toHaveBeenCalledExactlyOnceWith(clearAssistantHistory);
    });
  });

  describe('the sign-in listener', () => {
    it.each(['', 'TRUE', undefined])('is not registered when VITE_ASSISTANT_ENABLED is "%s"', async (value) => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', value);

      await import('@/components/assistant');

      expect(signIn.register).not.toHaveBeenCalled();
    });

    it("drops other accounts' conversations, registered as the module loads when enabled", async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      await import('@/components/assistant');
      const { keepAssistantHistoryOf } = await import('@/components/assistant/history-storage');

      expect(signIn.register).toHaveBeenCalledExactlyOnceWith(keepAssistantHistoryOf);
    });
  });

  describe('AssistantProvider', () => {
    it('is a plain passthrough when disabled: renders children, is not AssistantUIProvider', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

      const { AssistantProvider } = await import('@/components/assistant');
      const { AssistantUIProvider } = await import('@/contexts/AssistantUIContext');

      expect(AssistantProvider).not.toBe(AssistantUIProvider);
      render(<AssistantProvider><div>child content</div></AssistantProvider>);
      expect(screen.getByText('child content')).toBeInTheDocument();
    });

    it('is a passthrough for any value other than the literal string "true"', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'TRUE');

      const { AssistantProvider } = await import('@/components/assistant');
      const { AssistantUIProvider } = await import('@/contexts/AssistantUIContext');

      expect(AssistantProvider).not.toBe(AssistantUIProvider);
      render(<AssistantProvider><div>child content</div></AssistantProvider>);
      expect(screen.getByText('child content')).toBeInTheDocument();
    });

    it('is the real AssistantUIProvider when enabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { AssistantProvider } = await import('@/components/assistant');
      const { AssistantUIProvider } = await import('@/contexts/AssistantUIContext');

      expect(AssistantProvider).toBe(AssistantUIProvider);
    });
  });

  describe('AssistantHeaderSlot / AssistantResultSlot', () => {
    it('render nothing when disabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

      const { AssistantHeaderSlot, AssistantResultSlot } = await import('@/components/assistant');
      const { container: header } = render(<AssistantHeaderSlot />);
      const { container: result } = render(<AssistantResultSlot projectId="p1" />);

      expect(header).toBeEmptyDOMElement();
      expect(result).toBeEmptyDOMElement();
    });

    it('render nothing for any value other than the literal string "true"', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'TRUE');

      const { AssistantHeaderSlot, AssistantResultSlot } = await import('@/components/assistant');
      const { container: header } = render(<AssistantHeaderSlot />);
      const { container: result } = render(<AssistantResultSlot projectId="p1" />);

      expect(header).toBeEmptyDOMElement();
      expect(result).toBeEmptyDOMElement();
    });

    it('show their buttons once the chunk has loaded when enabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { AssistantHeaderSlot, AssistantResultSlot } = await import('@/components/assistant');
      render(<AssistantHeaderSlot />);
      render(<AssistantResultSlot projectId="p1" />);
      expect(screen.queryByRole('button')).not.toBeInTheDocument();
      await settleImports();

      expect(screen.getByRole('button', { name: 'header trigger' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'result trigger p1' })).toBeInTheDocument();
    });
  });

  describe('AssistantProfileSlot', () => {
    it('renders nothing when disabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

      const { AssistantProfileSlot } = await import('@/components/assistant');
      const { container } = render(<AssistantProfileSlot />);

      expect(container).toBeEmptyDOMElement();
    });

    it('renders nothing for any value other than the literal string "true"', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'TRUE');

      const { AssistantProfileSlot } = await import('@/components/assistant');
      const { container } = render(<AssistantProfileSlot />);

      expect(container).toBeEmptyDOMElement();
    });

    it('shows the privacy card once its chunk has loaded when enabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { AssistantProfileSlot } = await import('@/components/assistant');
      render(<AssistantProfileSlot />);
      await settleImports();

      expect(screen.getByText('privacy card')).toBeInTheDocument();
    });
  });

  describe('useAssistantGuide', () => {
    it.each(['', 'TRUE', undefined])('returns null and never loads the guide when VITE_ASSISTANT_ENABLED is "%s"', async (value) => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', value);

      const { useAssistantGuide } = await import('@/components/assistant');
      const { result } = renderHook(() => useAssistantGuide());
      await settleImports();

      expect(result.current).toBeNull();
      expect(guideChunk.loads).toBe(0);
    });

    it('returns null while the chunk loads, then the guide module', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { useAssistantGuide } = await import('@/components/assistant');
      const { result } = renderHook(() => useAssistantGuide());

      expect(result.current).toBeNull();
      await guideChunk.settle();
      expect(result.current).toHaveProperty('AssistantDocsSection');
      expect(result.current).toHaveProperty('AssistantDocsNavLabel');
    });

    it('loads the chunk once however many callers ask', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { useAssistantGuide } = await import('@/components/assistant');
      const first = renderHook(() => useAssistantGuide());
      const second = renderHook(() => useAssistantGuide());

      await guideChunk.settle();

      expect(first.result.current).not.toBeNull();
      expect(second.result.current).toBe(first.result.current);
      expect(guideChunk.loads).toBe(1);
    });

    it('stays null when the chunk fails to load, and reports it once', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      guideFails = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

      const { useAssistantGuide } = await import('@/components/assistant');
      const first = renderHook(() => useAssistantGuide());
      const second = renderHook(() => useAssistantGuide());
      await guideChunk.settle();

      expect(first.result.current).toBeNull();
      expect(second.result.current).toBeNull();
      expect(consoleError).toHaveBeenCalledTimes(1);
      expect(consoleError).toHaveBeenCalledWith('[ERROR] Assistant guide failed to load', {
        error: expect.any(String),
      });
      expect(sentry.captureException).toHaveBeenCalledTimes(1);
      expect(sentry.captureException).toHaveBeenCalledWith(expect.any(Error));
      consoleError.mockRestore();
    });

    it('reports a failure that lands after the hook unmounted', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      guideFails = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

      const { useAssistantGuide } = await import('@/components/assistant');
      const { unmount } = renderHook(() => useAssistantGuide());
      unmount();
      await guideChunk.settle();

      expect(sentry.captureException).toHaveBeenCalledTimes(1);
      consoleError.mockRestore();
    });

    it('tries the import again on the next mount after a failed load', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      guideFails = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

      const { useAssistantGuide } = await import('@/components/assistant');
      const failed = renderHook(() => useAssistantGuide());
      await guideChunk.settle();
      expect(failed.result.current).toBeNull();
      failed.unmount();

      guideFails = false;
      const retried = renderHook(() => useAssistantGuide());
      await guideChunk.settle();

      expect(retried.result.current).not.toBeNull();
      expect(guideChunk.loads).toBe(2);
      expect(sentry.captureException).toHaveBeenCalledTimes(1);
      consoleError.mockRestore();
    });

    it('hands a remount the loaded module on its first render', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { useAssistantGuide } = await import('@/components/assistant');
      const first = renderHook(() => useAssistantGuide());
      await guideChunk.settle();
      expect(first.result.current).not.toBeNull();
      first.unmount();

      const seen: unknown[] = [];
      renderHook(() => {
        const guide = useAssistantGuide();
        seen.push(guide);
        return guide;
      });

      expect(seen[0]).not.toBeNull();
      expect(seen.every((guide) => guide !== null)).toBe(true);
    });
  });

  describe('a slot whose chunk fails', () => {
    it('renders nothing and leaves the page around it alone', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      triggers.throws = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
      const { AssistantHeaderSlot, AssistantResultSlot, AssistantProfileSlot } = await import(
        '@/components/assistant'
      );

      render(
        <>
          <p>page content</p>
          <AssistantHeaderSlot />
          <AssistantResultSlot projectId="p1" />
          <AssistantProfileSlot />
        </>
      );
      await settleImports();

      // All three reached the render that throws, so what follows is not the page before they loaded.
      expect([...triggers.threw].sort()).toEqual(['header', 'profile', 'result']);
      expect(screen.getByText('page content')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.queryByRole('button')).not.toBeInTheDocument();
      consoleError.mockRestore();
    });
  });

  describe('a header slot whose button threw on one page', () => {
    it('is tried again on the next page', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      triggers.throws = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
      const { AssistantHeaderSlot } = await import('@/components/assistant');
      const { rerender } = render(<AssistantHeaderSlot resetKey="/about" />);
      await settleImports();
      expect([...triggers.threw]).toEqual(['header']);

      triggers.throws = false;
      rerender(<AssistantHeaderSlot resetKey="/about" />);
      expect(screen.queryByRole('button')).not.toBeInTheDocument();
      rerender(<AssistantHeaderSlot resetKey="/faq" />);

      expect(screen.getByRole('button', { name: 'header trigger' })).toBeInTheDocument();
      consoleError.mockRestore();
    });
  });

  describe('useAssistantProjectScope', () => {
    async function importHarness() {
      const { AssistantProvider, useAssistantProjectScope } = await import('@/components/assistant');
      const { useAssistantUI } = await import('@/contexts/AssistantUIContext');

      function Reader() {
        const { projectId, openAssistant, closeAssistant } = useAssistantUI();
        return (
          <>
            <span data-testid="panel-project">{projectId ?? 'none'}</span>
            <button onClick={() => openAssistant()}>open</button>
            <button onClick={closeAssistant}>close</button>
          </>
        );
      }
      function ScopedChild({ id }: { id: string | undefined }) {
        useAssistantProjectScope(id);
        return null;
      }
      function Harness({ scoped, id }: { scoped: boolean; id: string | undefined }) {
        return (
          <AssistantProvider>
            <Reader />
            {scoped && <ScopedChild id={id} />}
          </AssistantProvider>
        );
      }
      return Harness;
    }

    it('lets the header open the panel for the page project, and forgets it when the page unmounts', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      const user = userEvent.setup();

      const { rerender } = render(<Harness scoped id="project-9" />);
      await user.click(screen.getByText('open'));
      expect(screen.getByTestId('panel-project')).toHaveTextContent('project-9');

      await user.click(screen.getByText('close'));
      rerender(<Harness scoped={false} id="project-9" />);
      await user.click(screen.getByText('open'));
      expect(screen.getByTestId('panel-project')).toHaveTextContent('none');
    });

    it('follows the page project as it changes and clears it when the id goes away', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      const user = userEvent.setup();

      const { rerender } = render(<Harness scoped id="project-1" />);
      rerender(<Harness scoped id="project-2" />);
      await user.click(screen.getByText('open'));
      expect(screen.getByTestId('panel-project')).toHaveTextContent('project-2');

      await user.click(screen.getByText('close'));
      rerender(<Harness scoped id={undefined} />);
      await user.click(screen.getByText('open'));
      expect(screen.getByTestId('panel-project')).toHaveTextContent('none');
    });

    it('is a no-op when disabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

      const { useAssistantProjectScope } = await import('@/components/assistant');

      expect(() => renderHook(() => useAssistantProjectScope('project-9'))).not.toThrow();
    });
  });

  describe('useForgetAssistantProject', () => {
    const KEY = 'assistant-chat:v1:u1:project-9';
    const OTHER_KEY = 'assistant-chat:v1:u1:project-8';

    async function importHarness() {
      const { AssistantProvider, useForgetAssistantProject } = await import('@/components/assistant');
      const { useAssistantUI } = await import('@/contexts/AssistantUIContext');

      function Harness({ openFor }: { openFor: string }) {
        const { projectId, openAssistant } = useAssistantUI();
        const forget = useForgetAssistantProject();
        return (
          <>
            <span data-testid="panel-project">{projectId ?? 'none'}</span>
            <button onClick={() => openAssistant(openFor)}>open</button>
            <button onClick={() => forget('project-9')}>forget</button>
          </>
        );
      }
      return ({ openFor }: { openFor: string }) => (
        <AssistantProvider>
          <Harness openFor={openFor} />
        </AssistantProvider>
      );
    }

    beforeEach(() => {
      window.sessionStorage.clear();
      window.sessionStorage.setItem(KEY, '[]');
      window.sessionStorage.setItem(OTHER_KEY, '[]');
    });

    it('removes the conversation and makes the panel forget a project it was opened for', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      const user = userEvent.setup();

      render(<Harness openFor="project-9" />);
      await user.click(screen.getByText('open'));
      await user.click(screen.getByText('forget'));

      expect(window.sessionStorage.getItem(KEY)).toBeNull();
      expect(window.sessionStorage.getItem(OTHER_KEY)).not.toBeNull();
      expect(screen.getByTestId('panel-project')).toHaveTextContent('none');
    });

    it('leaves a panel opened for another project alone', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      const user = userEvent.setup();

      render(<Harness openFor="project-8" />);
      await user.click(screen.getByText('open'));
      await user.click(screen.getByText('forget'));

      expect(window.sessionStorage.getItem(KEY)).toBeNull();
      expect(screen.getByTestId('panel-project')).toHaveTextContent('project-8');
    });

    it('is a no-op when disabled', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');
      const { useForgetAssistantProject } = await import('@/components/assistant');

      const { result } = renderHook(() => useForgetAssistantProject());
      result.current('project-9');

      expect(window.sessionStorage.getItem(KEY)).not.toBeNull();
    });
  });

  describe('a project left, told between tabs', () => {
    const PROJECT = '3f2a9c1e-7b4d-4e8a-9c2f-1a5b6d7e8f90';
    const CHANNEL = 'become-assistant';
    const LEFT = { type: 'project-left', projectId: PROJECT };

    async function importHarness() {
      const { AssistantProvider, useForgetAssistantProject, useProjectsLeftElsewhere } = await import(
        '@/components/assistant'
      );
      const { useAssistantUI } = await import('@/contexts/AssistantUIContext');

      function Harness() {
        useProjectsLeftElsewhere();
        const { projectId, openAssistant } = useAssistantUI();
        const forget = useForgetAssistantProject();
        return (
          <>
            <span data-testid="panel-project">{projectId ?? 'none'}</span>
            <button onClick={() => openAssistant(PROJECT)}>open</button>
            <button onClick={() => forget(PROJECT)}>forget</button>
          </>
        );
      }
      return () => (
        <AssistantProvider>
          <Harness />
        </AssistantProvider>
      );
    }

    beforeEach(() => {
      FakeBroadcastChannel.reset();
      vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
    });

    afterEach(() => {
      vi.unstubAllGlobals();
    });

    it('is heard by the listener of another tab', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      render(<Harness />);
      // Another copy of the module, as another tab has one.
      vi.resetModules();
      const otherTab = await import('@/components/assistant/project-left-broadcast');
      const heard = vi.fn();
      const stopListening = otherTab.listenForProjectsLeft(heard);

      await userEvent.click(screen.getByText('forget'));

      expect(heard).toHaveBeenCalledExactlyOnceWith(PROJECT);
      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
      stopListening();
    });

    it('is not heard by the tab that announced it', async () => {
      const { announceProjectLeft, listenForProjectsLeft } = await import(
        '@/components/assistant/project-left-broadcast'
      );
      const heard = vi.fn();
      const stopListening = listenForProjectsLeft(heard);

      announceProjectLeft(PROJECT);

      expect(FakeBroadcastChannel.posted).toEqual([LEFT]);
      expect(heard).not.toHaveBeenCalled();
      stopListening();
    });

    it('keeps one channel while the panel changes its project, and closes it with the listener', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      const { unmount } = render(<Harness />);
      const channel = FakeBroadcastChannel.firstOpen(CHANNEL);
      expect(channel).toBeDefined();
      const otherTab = new FakeBroadcastChannel(CHANNEL);

      await userEvent.click(screen.getByText('open'));
      expect(FakeBroadcastChannel.firstOpen(CHANNEL)).toBe(channel);
      expect(FakeBroadcastChannel.openCount(CHANNEL)).toBe(2);
      // The listener knows the project the panel has now, not the one it was mounted with.
      act(() => otherTab.postMessage(LEFT));
      expect(screen.getByTestId('panel-project')).toHaveTextContent('none');

      unmount();
      expect(FakeBroadcastChannel.openCount(CHANNEL)).toBe(1);
      otherTab.close();
    });

    it('is not posted by a tab that has no channel open', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const Harness = await importHarness();
      const { announceProjectLeft } = await import('@/components/assistant/project-left-broadcast');
      const { unmount } = render(<Harness />);
      unmount();

      announceProjectLeft(PROJECT);

      expect(FakeBroadcastChannel.posted).toEqual([]);
    });

    it('opens no channel and posts nothing in a build without the flag', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');
      const Harness = await importHarness();
      render(<Harness />);

      await userEvent.click(screen.getByText('forget'));

      expect(FakeBroadcastChannel.openCount(CHANNEL)).toBe(0);
      expect(FakeBroadcastChannel.posted).toEqual([]);
    });
  });
});
