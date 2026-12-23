/**
 * A named channel between the tabs of this browser, over BroadcastChannel, which is
 * same-origin and never delivers a message to the instance that posted it. Where it is not
 * defined (an old browser, server rendering) or cannot be opened, opening returns a channel
 * that does nothing.
 */

export interface TabBroadcast<T> {
  readonly post: (message: T) => void;
  readonly close: () => void;
}

const NOOP: TabBroadcast<unknown> = { post: () => undefined, close: () => undefined };

/**
 * Opens the channel `name` and calls `onMessage` with what `parse` makes of each message
 * another tab posts. A message `parse` answers with null is ignored. Close the result when
 * the owner unmounts.
 */
export function openTabBroadcast<T>(
  name: string,
  parse: (data: unknown) => T | null,
  onMessage: (message: T) => void
): TabBroadcast<T> {
  if (typeof BroadcastChannel === 'undefined') {
    return NOOP;
  }
  let channel: BroadcastChannel;
  try {
    channel = new BroadcastChannel(name);
  } catch {
    return NOOP;
  }
  channel.onmessage = (event: MessageEvent<unknown>) => {
    const message = parse(event.data);
    if (message !== null) {
      onMessage(message);
    }
  };
  return {
    post: (message) => {
      try {
        channel.postMessage(message);
      } catch {
        // A closed channel leaves what this tab has done for itself intact.
      }
    },
    close: () => {
      channel.onmessage = null;
      channel.close();
    },
  };
}
