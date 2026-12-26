import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useScrollSpy } from '@/hooks/useScrollSpy';

describe('useScrollSpy', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('returns defaultId as initial activeId', () => {
    const { result } = renderHook(() =>
      useScrollSpy(['section-a', 'section-b'], 'section-a')
    );

    expect(result.current.activeId).toBe('section-a');
  });

  it('returns scrollToSection function', () => {
    const { result } = renderHook(() =>
      useScrollSpy(['section-a'], 'section-a')
    );

    expect(typeof result.current.scrollToSection).toBe('function');
  });

  it('scrollToSection calls window.scrollTo with smooth behavior', () => {
    vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});

    const el = document.createElement('div');
    el.id = 'section-a';
    document.body.appendChild(el);
    vi.spyOn(el, 'getBoundingClientRect').mockReturnValue({
      top: 200, bottom: 400, left: 0, right: 0,
      width: 0, height: 200, x: 0, y: 200, toJSON: () => {},
    });

    const { result } = renderHook(() =>
      useScrollSpy(['section-a'], 'section-a')
    );

    act(() => {
      result.current.scrollToSection('section-a');
    });

    expect(globalThis.scrollTo).toHaveBeenCalledWith(
      expect.objectContaining({ behavior: 'smooth' })
    );

    document.body.removeChild(el);
  });

  it('scrollToSection jumps for a person who asked for less motion', () => {
    vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});
    vi.spyOn(globalThis, 'matchMedia').mockReturnValue({ matches: true } as MediaQueryList);

    const el = document.createElement('div');
    el.id = 'section-a';
    document.body.appendChild(el);

    const { result } = renderHook(() =>
      useScrollSpy(['section-a'], 'section-a')
    );

    act(() => {
      result.current.scrollToSection('section-a');
    });

    expect(globalThis.scrollTo).toHaveBeenCalledWith(
      expect.objectContaining({ behavior: 'auto' })
    );

    document.body.removeChild(el);
  });

  it('scrollToSection focuses the heading of the section without scrolling to it', () => {
    vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});

    const el = document.createElement('div');
    el.id = 'section-a';
    el.innerHTML = '<h2>First</h2><h2>Second</h2>';
    document.body.appendChild(el);
    const heading = el.querySelector('h2')!;
    const focus = vi.spyOn(heading, 'focus');

    const { result } = renderHook(() =>
      useScrollSpy(['section-a'], 'section-a')
    );

    act(() => {
      result.current.scrollToSection('section-a');
    });

    expect(document.activeElement).toBe(heading);
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });

    document.body.removeChild(el);
  });

  it.each([
    { arrives: 'above it', movedBy: 600, scrolls: 1 },
    { arrives: 'below it', movedBy: 0, scrolls: 0 },
  ])('scrolls again to the focused heading only when a section arrives $arrives', ({ movedBy, scrolls }) => {
    vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});
    const el = document.createElement('div');
    el.id = 'section-b';
    el.innerHTML = '<h2>Second</h2><button>Inside</button>';
    document.body.appendChild(el);
    const place = vi.spyOn(el, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 500, 100, 100));
    const { result, rerender } = renderHook(({ ids }) => useScrollSpy(ids, 'section-b'), {
      initialProps: { ids: ['section-b'] },
    });
    act(() => {
      result.current.scrollToSection('section-b');
    });
    vi.mocked(globalThis.scrollTo).mockClear();

    place.mockReturnValue(new DOMRect(0, 500 + movedBy, 100, 100));
    rerender({ ids: ['section-a', 'section-b'] });

    expect(globalThis.scrollTo).toHaveBeenCalledTimes(scrolls);
    el.remove();
  });

  it('leaves the page alone when the focus has gone on from the heading', () => {
    vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});
    const el = document.createElement('div');
    el.id = 'section-b';
    el.innerHTML = '<h2>Second</h2><button>Inside</button>';
    document.body.appendChild(el);
    const place = vi.spyOn(el, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 500, 100, 100));
    const { result, rerender } = renderHook(({ ids }) => useScrollSpy(ids, 'section-b'), {
      initialProps: { ids: ['section-b'] },
    });
    act(() => {
      result.current.scrollToSection('section-b');
    });
    el.querySelector('button')!.focus();
    vi.mocked(globalThis.scrollTo).mockClear();

    place.mockReturnValue(new DOMRect(0, 1100, 100, 100));
    rerender({ ids: ['section-a', 'section-b'] });

    expect(globalThis.scrollTo).not.toHaveBeenCalled();
    el.remove();
  });

  it('adds and removes scroll event listener', () => {
    const addSpy = vi.spyOn(globalThis, 'addEventListener');
    const removeSpy = vi.spyOn(globalThis, 'removeEventListener');

    const { unmount } = renderHook(() =>
      useScrollSpy(['section-a'], 'section-a')
    );

    expect(addSpy).toHaveBeenCalledWith('scroll', expect.any(Function));

    unmount();

    expect(removeSpy).toHaveBeenCalledWith('scroll', expect.any(Function));
  });

  it('updates activeId when a section is in the viewport on scroll', () => {
    const elA = document.createElement('div');
    elA.id = 'section-a';
    document.body.appendChild(elA);

    const elB = document.createElement('div');
    elB.id = 'section-b';
    document.body.appendChild(elB);

    vi.spyOn(elA, 'getBoundingClientRect').mockReturnValue({
      top: -500, bottom: -300, left: 0, right: 0,
      width: 0, height: 200, x: 0, y: -500, toJSON: () => {},
    });

    vi.spyOn(elB, 'getBoundingClientRect').mockReturnValue({
      top: 100, bottom: 200, left: 0, right: 0,
      width: 0, height: 100, x: 0, y: 100, toJSON: () => {},
    });

    const { result } = renderHook(() =>
      useScrollSpy(['section-a', 'section-b'], 'section-a')
    );

    act(() => {
      globalThis.dispatchEvent(new Event('scroll'));
    });

    expect(result.current.activeId).toBe('section-b');

    document.body.removeChild(elA);
    document.body.removeChild(elB);
  });

  it('scrollToSection does nothing when element does not exist', () => {
    vi.spyOn(document, 'getElementById').mockReturnValue(null);
    vi.spyOn(globalThis, 'scrollTo').mockImplementation(() => {});

    const { result } = renderHook(() =>
      useScrollSpy(['section-a'], 'section-a')
    );

    act(() => {
      result.current.scrollToSection('nonexistent');
    });

    expect(globalThis.scrollTo).not.toHaveBeenCalled();
  });
});
