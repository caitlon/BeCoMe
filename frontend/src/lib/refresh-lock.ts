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

/** How long a tab waits for another one, which may be suspended in the middle of a refresh. */
export const LOCK_WAIT_MS = 10_000;

/**
 * Runs `work` while no other tab runs its own. `work` learns whether this tab had to wait: if
 * so, another tab has just refreshed, and the session may be good again. Where there is no
 * lock to take, and after LOCK_WAIT_MS of waiting, `work` runs without it.
 */
export async function withRefreshLock(work: (waited: boolean) => Promise<void>): Promise<void> {
  const locks: LockManager | undefined = navigator.locks;
  if (!locks) return work(false);

  let started = false;
  const run = (waited: boolean) => {
    started = true;
    return work(waited);
  };
  const patience = new AbortController();
  const timer = setTimeout(() => patience.abort(), LOCK_WAIT_MS);
  try {
    await locks.request(LOCK_NAME, { ifAvailable: true }, (lock) => (lock ? run(false) : undefined));
    if (!started) await locks.request(LOCK_NAME, { signal: patience.signal }, () => run(true));
  } catch (error) {
    if (started) throw error;
    return work(true);
  } finally {
    clearTimeout(timer);
  }
}
