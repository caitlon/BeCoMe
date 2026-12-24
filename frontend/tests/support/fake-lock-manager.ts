// An in-memory navigator.locks for tests. Like the real one it has a queue for every name and
// serves waiting requests in order, and it knows the two options the app uses.

export class FakeLockManager {
  /** The requests that wait for each lock that is held. */
  private readonly queues = new Map<string, Array<() => void>>();

  async request(
    name: string,
    options: LockOptions,
    callback: (lock: Lock | null) => unknown
  ): Promise<unknown> {
    const queue = this.queues.get(name);
    if (queue && options.ifAvailable) return callback(null);
    if (queue) await this.turn(queue, options.signal);
    else this.queues.set(name, []);
    try {
      return await callback({ name, mode: 'exclusive' });
    } finally {
      const next = this.queues.get(name)?.shift();
      if (next) next();
      else this.queues.delete(name);
    }
  }

  private turn(queue: Array<() => void>, signal?: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
      queue.push(resolve);
      signal?.addEventListener('abort', () => {
        const place = queue.indexOf(resolve);
        if (place !== -1) queue.splice(place, 1);
        reject(signal.reason);
      });
    });
  }
}
