import { describe, it, expect } from 'vitest';
import { finishBeforeReload, runningWorkSucceeded } from '@/lib/reload-hold';
import { deferred } from '@tests/support/deferred';

describe('runningWorkSucceeded', () => {
  it('resolves after whoever waited for the result has used it', async () => {
    const download = deferred<string>();
    const saved: string[] = [];
    // The layers between a request and the page that saves the file.
    const request = async () => finishBeforeReload(download.promise);
    const client = async () => request();
    void (async () => {
      saved.push(await client());
    })();
    const savedBySettled = runningWorkSucceeded().then(() => [...saved]);

    download.resolve('file');

    expect(await savedBySettled).toEqual(['file']);
  });

  it('is true at once when nothing is running', async () => {
    await expect(runningWorkSucceeded()).resolves.toBe(true);
  });

  it('is false when one of several failed, and waits for the others', async () => {
    const failing = deferred<string>();
    const slow = deferred<string>();
    finishBeforeReload(failing.promise).catch(() => {});
    void finishBeforeReload(slow.promise);
    let answer: boolean | undefined;
    const asked = runningWorkSucceeded().then((succeeded) => {
      answer = succeeded;
    });

    failing.reject(new Error('refused'));
    await new Promise((resolve) => setTimeout(resolve));
    expect(answer).toBeUndefined();

    slow.resolve('done');
    await asked;
    expect(answer).toBe(false);
  });
});
