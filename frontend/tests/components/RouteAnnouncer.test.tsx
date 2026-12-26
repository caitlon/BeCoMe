import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';
import { RouteAnnouncer } from '@/components/RouteAnnouncer';
import { PageLoader } from '@/components/PageLoader';
import { useDocumentTitle } from '@/hooks/useDocumentTitle';

// Shared navigate function, set by NavigateHelper inside MemoryRouter
let navigateFn: (path: string) => void;

function NavigateHelper() {
  const navigate = useNavigate();
  navigateFn = navigate;
  return null;
}

// Helper to render with router at a given path
function renderAnnouncer(initialPath = '/') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <RouteAnnouncer />
    </MemoryRouter>
  );
}

// Helper to render with router + NavigateHelper (for route change tests)
function renderWithNavigate(initialPath = '/') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <RouteAnnouncer />
      <NavigateHelper />
    </MemoryRouter>
  );
}

describe('RouteAnnouncer', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    // Create main-content element for focus tests
    const main = document.createElement('main');
    main.id = 'main-content';
    document.body.appendChild(main);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.title = '';
    const main = document.getElementById('main-content');
    if (main) main.remove();
  });

  it('renders with aria-live="polite" and aria-atomic="true"', () => {
    renderAnnouncer();

    const region = screen.getByRole('status');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toHaveAttribute('aria-atomic', 'true');
  });

  it('has sr-only class', () => {
    renderAnnouncer();

    const region = screen.getByRole('status');
    expect(region).toHaveClass('sr-only');
  });

  it('announces nothing on initial render', () => {
    renderAnnouncer();

    act(() => { vi.advanceTimersByTime(200); });

    const region = screen.getByRole('status');
    expect(region).toHaveTextContent('');
  });

  it('leaves focus alone on the first render so the skip link stays the first Tab stop', () => {
    const main = document.getElementById('main-content')!;
    const focusSpy = vi.spyOn(main, 'focus');
    document.title = 'About the Method - BeCoMe';

    renderAnnouncer();

    act(() => { vi.advanceTimersByTime(200); });

    expect(focusSpy).not.toHaveBeenCalled();
    expect(main).not.toHaveAttribute('tabindex');
    expect(screen.getByRole('status')).toHaveTextContent('');
  });

  it('moves focus to main-content on a later route change', () => {
    const main = document.getElementById('main-content')!;
    const focusSpy = vi.spyOn(main, 'focus');

    renderWithNavigate();
    expect(focusSpy).not.toHaveBeenCalled();

    act(() => { navigateFn('/about'); });

    expect(focusSpy).toHaveBeenCalledTimes(1);
    expect(focusSpy).toHaveBeenCalledWith({ preventScroll: true });
  });

  it('announces document.title after route change', () => {
    document.title = 'Projects - BeCoMe';

    renderWithNavigate();

    act(() => { navigateFn('/projects'); });
    act(() => { vi.advanceTimersByTime(150); });

    expect(screen.getByRole('status')).toHaveTextContent('Projects - BeCoMe');
  });

  it('calls window.scrollTo(0, 0) on route change', () => {
    renderWithNavigate();

    act(() => { navigateFn('/about'); });

    expect(window.scrollTo).toHaveBeenCalledWith(0, 0);
  });

  it('focuses main-content element and sets tabindex="-1"', () => {
    const main = document.getElementById('main-content')!;
    const focusSpy = vi.spyOn(main, 'focus');

    renderWithNavigate();

    act(() => { navigateFn('/projects'); });

    expect(main).toHaveAttribute('tabindex', '-1');
    expect(focusSpy).toHaveBeenCalledWith({ preventScroll: true });
  });

  it('retries focusing main-content via rAF when element is missing', () => {
    // Remove main-content so retry logic kicks in
    const main = document.getElementById('main-content')!;
    main.remove();

    const rAFSpy = vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation((_cb) => {
      // Don't actually call callback to avoid infinite loop
      return 1;
    });
    const cancelSpy = vi.spyOn(globalThis, 'cancelAnimationFrame').mockImplementation(() => {});

    renderWithNavigate();

    act(() => { navigateFn('/projects'); });

    // focusMain should have called requestAnimationFrame since main-content is missing
    expect(rAFSpy).toHaveBeenCalled();

    rAFSpy.mockRestore();
    cancelSpy.mockRestore();
  });

  it('cancels rAF on cleanup when main-content is missing', () => {
    // Remove main-content
    const main = document.getElementById('main-content')!;
    main.remove();

    const cancelSpy = vi.spyOn(globalThis, 'cancelAnimationFrame').mockImplementation(() => {});
    vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation(() => 42);

    const { unmount } = renderWithNavigate();

    act(() => { navigateFn('/about'); });

    unmount();

    expect(cancelSpy).toHaveBeenCalledWith(42);

    cancelSpy.mockRestore();
  });

  it('does not re-announce when pathname stays the same', () => {
    document.title = 'Projects - BeCoMe';
    renderWithNavigate();

    // The first render only records the path, so navigate once to get an announcement
    act(() => { navigateFn('/projects'); });
    act(() => { vi.advanceTimersByTime(150); });
    expect(screen.getByRole('status')).toHaveTextContent('Projects - BeCoMe');

    // Change title, then navigate to same path with different search params
    document.title = 'Should Not Appear';
    act(() => { navigateFn('/projects?query=test'); });
    act(() => { vi.advanceTimersByTime(200); });

    // Still shows old announcement, since no new one triggered
    expect(screen.getByRole('status')).toHaveTextContent('Projects - BeCoMe');
  });

  describe('when the page waits for the data of its title', () => {
    let showPage: (title: string, ready: boolean) => void;

    /** Stands after the announcer, as the pages do, so its effects run after the announcer's. */
    function LoadingPage() {
      const [page, setPage] = useState({ title: 'Loading...', ready: false });
      showPage = (title, ready) => setPage({ title, ready });
      useDocumentTitle(page.title, { ready: page.ready });
      return null;
    }

    function PlainPage({ title }: { readonly title: string }) {
      useDocumentTitle(title);
      return null;
    }

    const renderPages = (initialPath: string) =>
      render(
        <MemoryRouter initialEntries={[initialPath]}>
          <RouteAnnouncer />
          <NavigateHelper />
          <Routes>
            <Route path="/projects" element={<PlainPage title="Projects" />} />
            <Route path="/projects/1" element={<LoadingPage />} />
            <Route path="/copy" element={<PlainPage title="Projects" />} />
            <Route path="/guarded" element={<PageLoader />} />
          </Routes>
        </MemoryRouter>
      );

    const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
    // The first status of the document: the spinner of a placeholder is one too.
    const announcer = () => screen.getAllByRole('status')[0];

    it('says nothing until the title is known, however long that takes', () => {
      renderPages('/projects');

      act(() => { navigateFn('/projects/1'); });
      pass(5000);
      expect(announcer()).toBeEmptyDOMElement();

      act(() => { showPage('Project: Budget', true); });
      pass(150);
      expect(announcer()).toHaveTextContent('Project: Budget - BeCoMe');
    });

    it('stays silent when an announced page loads again', () => {
      renderPages('/projects');
      act(() => { navigateFn('/projects/1'); });
      act(() => { showPage('Project: Budget', true); });
      pass(150);

      act(() => { showPage('Project: Budget', false); });
      act(() => { showPage('Project: New name', true); });
      pass(150);

      expect(announcer()).toHaveTextContent('Project: Budget - BeCoMe');
    });

    it('stays silent on a page opened by its address', () => {
      renderPages('/projects/1');

      act(() => { showPage('Project: Budget', true); });
      pass(150);

      expect(announcer()).toBeEmptyDOMElement();
    });

    it('announces the page a failed one returns to', () => {
      renderPages('/projects');
      act(() => { navigateFn('/projects/1'); });
      pass(150);

      act(() => { navigateFn('/projects'); });
      pass(150);

      expect(announcer()).toHaveTextContent('Projects - BeCoMe');
    });

    it('says nothing while a placeholder stands in for the page', () => {
      renderPages('/projects');

      act(() => { navigateFn('/guarded'); });
      pass(5000);
      expect(announcer()).toBeEmptyDOMElement();

      act(() => { navigateFn('/copy'); });
      pass(150);
      expect(announcer()).toHaveTextContent('Projects - BeCoMe');
    });

    it('is emptied between two pages with one title, so that the second is heard', () => {
      renderPages('/copy');
      act(() => { navigateFn('/projects'); });
      pass(150);
      expect(announcer()).toHaveTextContent('Projects - BeCoMe');

      act(() => { navigateFn('/copy'); });
      expect(announcer()).toBeEmptyDOMElement();
      pass(150);
      expect(announcer()).toHaveTextContent('Projects - BeCoMe');
    });
  });
});
