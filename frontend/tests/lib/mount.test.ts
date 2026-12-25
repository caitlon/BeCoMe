import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { isHydrating, isOverServerPage, setHydrating, setOverServerPage } from '@/lib/hydration';

const mocks = vi.hoisted(() => ({
  hydrateRoot: vi.fn(),
  render: vi.fn(),
  createRoot: vi.fn(),
  reactErrorHandler: vi.fn(),
  logError: vi.fn(),
}));

vi.mock('react-dom/client', () => ({
  hydrateRoot: mocks.hydrateRoot,
  createRoot: mocks.createRoot,
}));
vi.mock('@sentry/react', () => ({ reactErrorHandler: mocks.reactErrorHandler }));
vi.mock('@/lib/logger', () => ({ logger: { error: mocks.logError } }));

import { mountApp } from '@/lib/mount';

function rootWith(html: string, route?: string): HTMLElement {
  const root = document.createElement('div');
  root.innerHTML = html;
  if (route !== undefined) root.setAttribute('data-route', route);
  return root;
}

describe('mountApp', () => {
  const tree = 'the tree';
  const preloadPage = vi.fn(() => Promise.resolve());
  const handler = vi.fn();

  beforeEach(() => {
    setHydrating(false);
    preloadPage.mockClear();
    globalThis.history.pushState({}, '', '/about');
    mocks.logError.mockReset();
    mocks.hydrateRoot.mockReset();
    mocks.render.mockReset();
    mocks.createRoot.mockReset().mockReturnValue({ render: mocks.render });
    mocks.reactErrorHandler.mockReset().mockReturnValue(handler);
  });

  afterEach(() => {
    setHydrating(false);
    setOverServerPage(false);
  });

  it.each([
    ['hydrates', '<main>About</main>', '/about', 'en', true],
    ['replaces for a Czech visitor', '<main>About</main>', '/about', 'cs', true],
    ['replaces on the 404 page', '<main>404</main>', undefined, 'en', true],
    ['does not find', '', undefined, 'en', false],
  ] as const)('knows, before it renders, whether there is a page that it %s', async (_what, html, route, language, expected) => {
    let known: boolean | undefined;
    const look = () => {
      known = isOverServerPage();
    };
    mocks.hydrateRoot.mockImplementation(look);
    mocks.render.mockImplementation(look);

    await mountApp(rootWith(html, route), tree, language, preloadPage);

    expect(known).toBe(expected);
  });

  it('sets the hydrating flag before it hydrates prerendered English content', async () => {
    let hydratingWhenCalled: boolean | undefined;
    mocks.hydrateRoot.mockImplementation(() => {
      hydratingWhenCalled = isHydrating();
    });
    const root = rootWith('<main>About</main>', '/about');

    await mountApp(root, tree, 'en', preloadPage);

    expect(hydratingWhenCalled).toBe(true);
    expect(mocks.hydrateRoot).toHaveBeenCalledWith(root, tree, { onRecoverableError: handler });
    expect(mocks.createRoot).not.toHaveBeenCalled();
  });

  it('gives Sentry a callback, so a recoverable hydration error counts as handled', async () => {
    await mountApp(rootWith('<main>About</main>', '/about'), tree, 'en', preloadPage);

    expect(mocks.reactErrorHandler).toHaveBeenCalledWith(expect.any(Function));
  });

  it('logs a recoverable hydration error through the logger', async () => {
    await mountApp(rootWith('<main>About</main>', '/about'), tree, 'en', preloadPage);
    const callback = mocks.reactErrorHandler.mock.calls[0][0] as (error: unknown) => void;

    callback(new Error('mismatch'));
    callback('not an error object');

    expect(mocks.logError).toHaveBeenNthCalledWith(1, 'Recoverable hydration error', { error: 'mismatch' });
    expect(mocks.logError).toHaveBeenNthCalledWith(2, 'Recoverable hydration error', {
      error: 'not an error object',
    });
  });

  it('renders a fresh tree for a Czech visitor and leaves the flag off', async () => {
    await mountApp(rootWith('<main>About</main>', '/about'), tree, 'cs', preloadPage);

    expect(mocks.createRoot).toHaveBeenCalled();
    expect(mocks.render).toHaveBeenCalledWith(tree);
    expect(mocks.hydrateRoot).not.toHaveBeenCalled();
    expect(isHydrating()).toBe(false);
  });

  it('renders a fresh tree when the prerendered page is for another route', async () => {
    globalThis.history.pushState({}, '', '/case-study/unknown');

    await mountApp(rootWith('<main>About</main>', '/about'), tree, 'en', preloadPage);

    expect(mocks.render).toHaveBeenCalledWith(tree);
    expect(mocks.hydrateRoot).not.toHaveBeenCalled();
    expect(isHydrating()).toBe(false);
  });

  it('renders a fresh tree over the 404 page, which carries no route', async () => {
    await mountApp(rootWith('<main>404</main>'), tree, 'en', preloadPage);

    expect(mocks.render).toHaveBeenCalledWith(tree);
    expect(mocks.hydrateRoot).not.toHaveBeenCalled();
  });

  it('renders a fresh tree into an empty root and leaves the flag off', async () => {
    await mountApp(rootWith(''), tree, 'en', preloadPage);

    expect(mocks.render).toHaveBeenCalledWith(tree);
    expect(mocks.hydrateRoot).not.toHaveBeenCalled();
    expect(isHydrating()).toBe(false);
  });

  describe('over a page that the visitor can read', () => {
    it('loads the page that takes its place first', async () => {
      let loaded = () => {};
      preloadPage.mockReturnValueOnce(
        new Promise<void>((resolve) => {
          loaded = resolve;
        }),
      );

      const root = rootWith('<main>404</main>');
      document.body.append(root);

      const mounted = mountApp(root, tree, 'en', preloadPage);
      await Promise.resolve();
      expect(preloadPage).toHaveBeenCalledWith('/about');
      expect(mocks.createRoot).not.toHaveBeenCalled();

      loaded();
      await mounted;
      expect(mocks.render).toHaveBeenCalledWith(tree);
      root.remove();
    });

    it('waits for nothing while the page is hidden, when it hydrates, or when there is none', async () => {
      const hidden = rootWith('<main>About</main>', '/about');
      hidden.style.visibility = 'hidden';
      document.body.append(hidden);

      await mountApp(hidden, tree, 'cs', preloadPage);
      await mountApp(rootWith('<main>About</main>', '/about'), tree, 'en', preloadPage);
      await mountApp(rootWith(''), tree, 'en', preloadPage);

      expect(preloadPage).not.toHaveBeenCalled();
      hidden.remove();
    });
  });
});
