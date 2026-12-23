import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import * as Sentry from '@sentry/react';
import { retriedChunk } from '@/lib/retried-chunk';
import { deferred, type Deferred } from '@tests/support/deferred';

vi.mock('@sentry/react', () => ({ captureException: vi.fn() }));

const CHUNK = { name: 'chunk' };

describe('retriedChunk', () => {
  let attempts: Deferred<typeof CHUNK>[];
  let useChunk: ReturnType<typeof retriedChunk<typeof CHUNK>>;

  beforeEach(() => {
    vi.mocked(Sentry.captureException).mockClear();
    vi.spyOn(console, 'error').mockImplementation(() => {});
    attempts = [];
    useChunk = retriedChunk('Some chunk', () => {
      attempts.push(deferred());
      return attempts[attempts.length - 1].promise;
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  const onPage = (page: string) =>
    renderHook(({ attempt }) => useChunk(attempt), { initialProps: { attempt: page } });
  const load = (index: number) => act(async () => attempts[index].resolve(CHUNK));
  const fail = (index: number, reason: unknown = new Error('gone')) => act(async () => attempts[index].reject(reason));

  it('hands out null, then the chunk, loaded once for all callers', async () => {
    const first = onPage('/a');
    const second = onPage('/a');
    expect(first.result.current).toBeNull();

    await load(0);

    expect(first.result.current).toBe(CHUNK);
    expect(second.result.current).toBe(CHUNK);
    expect(attempts).toHaveLength(1);
  });

  it('does not load again for a new attempt or a new mount once it has loaded', async () => {
    const first = onPage('/a');
    await load(0);

    first.rerender({ attempt: '/b' });
    const seen: unknown[] = [];
    renderHook(() => seen.push(useChunk()));

    expect(seen[0]).toBe(CHUNK);
    expect(attempts).toHaveLength(1);
  });

  it('tries a failed load again when the attempt changes, and only then', async () => {
    const slot = onPage('/a');
    await fail(0);
    expect(slot.result.current).toBeNull();

    slot.rerender({ attempt: '/a' });
    expect(attempts).toHaveLength(1);
    slot.rerender({ attempt: '/b' });
    await load(1);

    expect(slot.result.current).toBe(CHUNK);
  });

  it('reports failures in a row once, however many callers and attempts there are', async () => {
    const slots = [onPage('/a'), onPage('/a')];
    const gone = new Error('gone');
    await fail(0, gone);
    slots.forEach((slot) => slot.rerender({ attempt: '/b' }));
    await fail(1, 'gone again');

    expect(attempts).toHaveLength(2);
    expect(Sentry.captureException).toHaveBeenCalledExactlyOnceWith(gone);
    expect(console.error).toHaveBeenCalledExactlyOnceWith('[ERROR] Some chunk failed to load', { error: 'gone' });
  });

  it('logs a reason that is not an Error as a string', async () => {
    onPage('/a');
    await fail(0, 42);

    expect(console.error).toHaveBeenCalledWith('[ERROR] Some chunk failed to load', { error: '42' });
  });
});
