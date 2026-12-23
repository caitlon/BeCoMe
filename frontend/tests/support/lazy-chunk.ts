import { act } from '@testing-library/react';
import { vi } from 'vitest';

type ImportOriginal = <T>() => Promise<T>;

/**
 * Waits until every dynamic import the test has started has been fetched, and lets React render
 * the result. It does not know whether anything was imported, so the test has to check that
 * itself. A mock factory that waits for anything but an import needs `LazyChunk.settle()`, which
 * waits for the factory too.
 *
 * Vitest tracks a dynamic import while it fetches the module and waits a tick after the fetch
 * ends; from there to the mock factory takes only microtasks, which that tick drains. So once
 * this returns, an import the component started has entered its factory and counted itself in
 * `LazyChunk.loads`, however slow the machine.
 */
export async function settleImports(): Promise<void> {
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

/**
 * Follows the imports of one module that a test mocks. Make a new one per test and wrap the
 * factory: `vi.doMock(path, chunk.track(factory))`. `doMock`, because a hoisted `vi.mock`
 * factory runs once per file and would count only the first import.
 */
export class LazyChunk {
  private readonly runs: Promise<unknown>[] = [];

  /** How many times the module has been imported afresh. */
  get loads(): number {
    return this.runs.length;
  }

  /** The same factory, with each of its runs recorded. */
  track(factory: (importOriginal: ImportOriginal) => unknown): (importOriginal: ImportOriginal) => Promise<unknown> {
    return (importOriginal) => {
      const run = (async () => factory(importOriginal))();
      this.runs.push(run);
      return run;
    };
  }

  /**
   * Waits for the import to reach the factory, for the factory to finish or fail, then for the
   * rest of the import and the loader's callbacks, and lets React render the result. Throws when
   * nothing imported the module, so an assertion after it cannot pass because it came too early.
   */
  async settle(): Promise<void> {
    await act(async () => {
      await vi.dynamicImportSettled();
      if (this.runs.length === 0) throw new Error('Nothing has started importing the chunk');
      await Promise.allSettled(this.runs);
      await vi.dynamicImportSettled();
    });
  }
}
