import { describe, it, expect } from 'vitest';
import { finishBeforeReload, runningWorkSettled } from '@/lib/reload-hold';
import { deferred } from '@tests/support/deferred';

describe('runningWorkSettled', () => {
  it('resolves after whoever waited for the result has used it', async () => {
    const download = deferred<string>();
    const saved: string[] = [];
    // The layers between a request and the page that saves the file.
    const request = async () => finishBeforeReload(download.promise);
    const client = async () => request();
    void (async () => {
      saved.push(await client());
    })();
    const savedBySettled = runningWorkSettled().then(() => [...saved]);

    download.resolve('file');

    expect(await savedBySettled).toEqual(['file']);
  });

  it('resolves at once when nothing is running', async () => {
    await expect(runningWorkSettled()).resolves.toBeUndefined();
  });
});
