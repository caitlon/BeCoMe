import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, within } from '@testing-library/react';
import { framerMotionMock, unauthenticatedAuthMock } from '@tests/utils';

vi.mock('@/contexts/AuthContext', () => unauthenticatedAuthMock);

vi.mock('framer-motion', () => framerMotionMock);

// Counts how often the guide module is evaluated, can make that import fail the way a
// stale hashed chunk does after a deploy, and settles once its mock factory has finished.
const guide = vi.hoisted(() => ({
  loads: 0,
  fails: false,
  sectionThrows: false,
  settled: Promise.resolve(),
}));

describe('Documentation assistant section', () => {
  beforeEach(() => {
    // The assistant module computes its build flag once at module scope, so the
    // page and the helpers that share its i18n instance are re-imported per test.
    vi.resetModules();
    guide.loads = 0;
    guide.fails = false;
    guide.sectionThrows = false;
    let markSettled = () => {};
    guide.settled = new Promise<void>((resolve) => {
      markSettled = resolve;
    });
    // Registered per test, not hoisted: a hoisted factory runs once per file.
    vi.doMock('@/components/assistant/AssistantGuide', async (importOriginal) => {
      guide.loads += 1;
      try {
        if (guide.fails) throw new Error('chunk failed');
        const original = await importOriginal<typeof import('@/components/assistant/AssistantGuide')>();
        if (!guide.sectionThrows) return original;
        return {
          ...original,
          AssistantDocsSection: () => {
            throw new Error('section failed');
          },
        };
      } finally {
        markSettled();
      }
    });
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  async function renderDocumentation() {
    const { default: Documentation } = await import('@/pages/Documentation');
    const { render } = await import('@tests/utils');
    return render(<Documentation />);
  }

  // Vitest tracks a dynamic import while it fetches the module and waits a tick after the
  // fetch ends; from there to the mock factory takes only microtasks, which that tick drains.
  // So once vi.dynamicImportSettled() returns, an import the page started has entered the
  // factory and counted itself in guide.loads, however slow the machine.

  // Waits for the guide's import to reach its factory, then for the factory to finish however
  // long a loaded machine takes, then for the rest of the import and the loader's callbacks,
  // and lets React render the result. Speed changes how long this takes, never what the
  // assertions after it see.
  async function settleGuide() {
    await act(async () => {
      await vi.dynamicImportSettled();
      if (guide.loads === 0) throw new Error('The page never started importing the guide');
      await guide.settled;
      await vi.dynamicImportSettled();
    });
  }

  // For a build that must not import the guide at all, where there is no factory to wait for.
  async function settleImports() {
    await act(async () => {
      await vi.dynamicImportSettled();
    });
  }

  function tocButtons() {
    const nav = screen.getByRole('navigation', { name: /table of contents|obsah/i });
    return within(nav).getAllByRole('button');
  }

  describe('in a build without the flag', () => {
    it('keeps the five sections and the five TOC entries, and never imports the guide', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', '');

      const { container } = await renderDocumentation();
      await settleImports();

      expect(tocButtons()).toHaveLength(5);
      expect(container.querySelector('#assistant')).not.toBeInTheDocument();
      expect(screen.queryByText('Where to find it')).not.toBeInTheDocument();
      expect(guide.loads).toBe(0);
    });
  });

  describe('in a build with the flag', () => {
    it('adds a sixth TOC entry and the section once the guide module has loaded', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { container } = await renderDocumentation();
      await settleGuide();

      expect(screen.getByRole('heading', { level: 2, name: 'Assistant' })).toBeInTheDocument();
      expect(container.querySelector('#assistant')).toBeInTheDocument();
      expect(tocButtons()).toHaveLength(6);
      expect(within(screen.getByRole('navigation', { name: /table of contents/i })).getByRole('button', { name: 'Assistant' })).toBeInTheDocument();
      expect(screen.getByText('You can send up to 60 messages an hour. When you reach the limit, the assistant tells you how many minutes to wait.')).toBeInTheDocument();
      expect(guide.loads).toBe(1);
    });

    it('shows neither the entry nor the section while the module is still loading', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { container } = await renderDocumentation();

      // First paint, before the import has resolved.
      expect(tocButtons()).toHaveLength(5);
      expect(container.querySelector('#assistant')).not.toBeInTheDocument();
      await settleGuide();
      expect(screen.getByRole('heading', { level: 2, name: 'Assistant' })).toBeInTheDocument();
    });

    it('keeps the page intact, with no empty TOC button, when the module fails to load', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      guide.fails = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

      const { container } = await renderDocumentation();
      await settleGuide();

      const buttons = tocButtons();
      expect(buttons).toHaveLength(5);
      for (const button of buttons) expect(button).toHaveAccessibleName();
      expect(container.querySelector('#assistant')).not.toBeInTheDocument();
      expect(container.querySelectorAll('section[id]')).toHaveLength(5);
      expect(guide.loads).toBe(1);
      expect(consoleError).toHaveBeenCalledWith('[ERROR] Assistant guide failed to load', expect.anything());
    });

    it('drops the TOC entry together with a section that throws while rendering', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      guide.sectionThrows = true;
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});

      const { container } = await renderDocumentation();
      await settleGuide();

      const buttons = tocButtons();
      expect(buttons).toHaveLength(5);
      for (const button of buttons) expect(button).toHaveAccessibleName();
      expect(container.querySelector('#assistant')).not.toBeInTheDocument();
      expect(consoleError).toHaveBeenCalledWith('[ERROR] React rendering error', expect.anything());
    });

    it('puts the section between visualization and the glossary', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      const { container } = await renderDocumentation();
      await settleGuide();
      expect(screen.getByRole('heading', { level: 2, name: 'Assistant' })).toBeInTheDocument();

      const ids = Array.from(container.querySelectorAll('section[id]')).map((s) => s.id);
      expect(ids).toEqual(['getting-started', 'expert-opinions', 'results', 'visualization', 'assistant', 'glossary']);
    });

    it('renders the bold UI labels and the link to the privacy notice', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      await renderDocumentation();
      await settleGuide();
      expect(screen.getByRole('heading', { level: 2, name: 'Assistant' })).toBeInTheDocument();

      expect(screen.getByText('Explain this result').tagName).toBe('STRONG');
      expect(screen.getByText("Hide my opinions from other members' assistant").tagName).toBe('STRONG');
      expect(screen.getByRole('link', { name: 'Privacy notice' })).toHaveAttribute('href', '/privacy');
    });

    it('points to the header button with its icon instead of a label', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');

      await renderDocumentation();
      await settleGuide();
      expect(screen.getByRole('heading', { level: 2, name: 'Assistant' })).toBeInTheDocument();

      const where = screen.getByText(/Sign in and click the assistant button/);
      expect(where.textContent).toBe("Sign in and click the assistant button  in the top bar. On a project's result page, Explain this result opens the assistant with that project already selected.");
      expect(where.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
      expect(within(where).getByText('Explain this result').tagName).toBe('STRONG');
    });

    it('speaks Czech when the language is Czech', async () => {
      vi.stubEnv('VITE_ASSISTANT_ENABLED', 'true');
      const { default: i18n } = await import('@/i18n');
      await i18n.changeLanguage('cs');

      await renderDocumentation();
      await settleGuide();

      expect(screen.getByRole('heading', { level: 2, name: 'Asistent' })).toBeInTheDocument();
      expect(screen.getByText('Za hodinu můžete poslat nejvýše 60 zpráv. Po dosažení limitu vám asistent řekne, kolik minut počkat.')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Zásady ochrany osobních údajů' })).toHaveAttribute('href', '/privacy');
      const where = screen.getByText(/klikněte na tlačítko asistenta/);
      expect(where.querySelector('svg')).toBeInTheDocument();
      expect(within(where).getByText('Vysvětlit výsledek').tagName).toBe('STRONG');
      await i18n.changeLanguage('en');
    });
  });
});
