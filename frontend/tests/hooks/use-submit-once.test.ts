import { describe, it, expect, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';

import { useSubmitOnce } from '@/hooks/use-submit-once';

/** A submit that stays in flight until the test settles it. */
const pendingSubmit = () => {
  let resolve!: () => void;
  let reject!: (error: Error) => void;
  const submit = vi.fn(
    (_value: string) =>
      new Promise<void>((onResolve, onReject) => {
        resolve = onResolve;
        reject = onReject;
      })
  );
  return { submit, resolve: () => resolve(), reject: (error: Error) => reject(error) };
};

describe('useSubmitOnce', () => {
  it('runs once for two calls in the same tick, passing the arguments through', async () => {
    const { submit, resolve } = pendingSubmit();
    const { result } = renderHook(() => useSubmitOnce(submit));

    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = result.current.run('first');
      second = result.current.run('second');
    });
    expect(submit).toHaveBeenCalledExactlyOnceWith('first');

    await act(async () => {
      resolve();
      await Promise.all([first, second]);
    });

    expect(submit).toHaveBeenCalledOnce();
  });

  it('is loading only while the call is running', async () => {
    const { submit, resolve } = pendingSubmit();
    const { result } = renderHook(() => useSubmitOnce(submit));

    expect(result.current.isLoading).toBe(false);

    let running!: Promise<void>;
    act(() => {
      running = result.current.run('value');
    });
    expect(result.current.isLoading).toBe(true);

    await act(async () => {
      resolve();
      await running;
    });
    expect(result.current.isLoading).toBe(false);
  });

  it('runs again after the first call ends', async () => {
    const submit = vi.fn().mockResolvedValue(undefined);
    const { result } = renderHook(() => useSubmitOnce(submit));

    await act(() => result.current.run());
    await act(() => result.current.run());

    expect(submit).toHaveBeenCalledTimes(2);
  });

  it('passes a rejection through and runs again after it', async () => {
    const { submit, resolve, reject } = pendingSubmit();
    const { result } = renderHook(() => useSubmitOnce(submit));

    let failing!: Promise<void>;
    act(() => {
      failing = result.current.run('first');
    });
    await act(async () => {
      reject(new Error('boom'));
      await expect(failing).rejects.toThrow('boom');
    });
    expect(result.current.isLoading).toBe(false);

    let retry!: Promise<void>;
    act(() => {
      retry = result.current.run('second');
    });
    await act(async () => {
      resolve();
      await retry;
    });

    expect(submit).toHaveBeenCalledTimes(2);
  });
});
