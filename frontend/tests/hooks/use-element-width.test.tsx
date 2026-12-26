import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, render, renderHook, screen } from '@testing-library/react';
import { useElementWidth } from '@/hooks/use-element-width';

const Measured = () => {
  const [ref, width] = useElementWidth<HTMLDivElement>(400);
  return <div ref={ref}>{width}</div>;
};

describe('useElementWidth', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('follows the width of its element, keeps the last one while hidden and stops on unmount', () => {
    let clientWidth = 320;
    let resize = () => {};
    const disconnect = vi.fn();
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => clientWidth);
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback: () => void) {
        resize = callback;
      }
      observe() {}
      disconnect = disconnect;
    });

    const { unmount } = render(<Measured />);
    expect(screen.getByText('320')).toBeInTheDocument();

    clientWidth = 612.4;
    act(() => resize());
    expect(screen.getByText('612')).toBeInTheDocument();

    clientWidth = 0;
    act(() => resize());
    expect(screen.getByText('612')).toBeInTheDocument();

    unmount();
    expect(disconnect).toHaveBeenCalledOnce();
  });

  it('keeps the initial width when its ref is on no element', () => {
    const { result } = renderHook(() => useElementWidth(400));

    expect(result.current[1]).toBe(400);
  });
});
