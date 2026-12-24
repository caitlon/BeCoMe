// An in-memory navigator.locks for tests, with one lock whatever the name. Like the real one it
// serves waiting requests in order, and it knows the two options the app uses.

export class FakeLockManager {
  private busy = false;
  private waiting: Array<() => void> = [];

  async request(
    name: string,
    options: LockOptions,
    callback: (lock: Lock | null) => unknown
  ): Promise<unknown> {
    if (this.busy && options.ifAvailable) return callback(null);
    if (this.busy) await this.turn(options.signal);
    this.busy = true;
    try {
      return await callback({ name, mode: 'exclusive' });
    } finally {
      const next = this.waiting.shift();
      if (next) next();
      else this.busy = false;
    }
  }

  private turn(signal?: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
      this.waiting.push(resolve);
      signal?.addEventListener('abort', () => {
        this.waiting = this.waiting.filter((other) => other !== resolve);
        reject(signal.reason);
      });
    });
  }
}
