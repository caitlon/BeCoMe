/**
 * Lets one tab of this browser at a time refresh the session.
 *
 * All tabs hold the same refresh cookie, and the API takes a refresh token that comes a second
 * time for a stolen one and ends the session. Two tabs that refresh at the same moment would
 * do exactly that. One after the other they are safe, because the second one sends the cookie
 * the first one got.
 *
 * The browser itself releases the lock when the tab that holds it closes or crashes.
 */

const LOCK_NAME = 'become-session-refresh';

/** Where the tabs that have waited in vain take turns, so that they do not all go on at once. */
const OVERDUE_LOCK_NAME = `${LOCK_NAME}-overdue`;

/** How long a tab waits for another one, which may be suspended in the middle of a refresh. */
export const LOCK_WAIT_MS = 10_000;

/**
 * Runs `work` once, after the tab that is at it now, or beside it when that one hangs. `work`
 * learns whether this tab had to wait: if so, another tab has just refreshed, and the session may
 * be good again. Where the browser has no lock or gives none, and when both waits have passed,
 * `work` runs without one.
 */
export async function withRefreshLock(work: (waited: boolean) => Promise<void>): Promise<void> {
  const locks: LockManager | undefined = navigator.locks;
  if (!locks) return work(false);

  let started = false;
  const attempt = async (name: string, options: LockOptions, waited: boolean) => {
    try {
      await locks.request(name, options, (lock) => {
        if (!lock) return undefined;
        started = true;
        return work(waited);
      });
    } catch (error) {
      if (started) throw error;
    }
  };

  await attempt(LOCK_NAME, { ifAvailable: true }, false);
  for (const name of [LOCK_NAME, OVERDUE_LOCK_NAME]) {
    if (started) return;
    const patience = new AbortController();
    const timer = setTimeout(() => patience.abort(), LOCK_WAIT_MS);
    await attempt(name, { signal: patience.signal }, true).finally(() => clearTimeout(timer));
  }
  if (!started) await work(true);
}
