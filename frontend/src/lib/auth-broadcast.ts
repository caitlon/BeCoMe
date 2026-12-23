/**
 * Tells the other tabs of this browser that the session changed, so a sign-out in
 * one tab signs every tab out at once instead of at its own next request.
 *
 * A message carries its type and nothing else: no user id, email, token or any other
 * data. A tab that receives one re-reads the session or drops it locally, and learns
 * nothing about who the user was. Where BroadcastChannel is not there (lib/tab-broadcast.ts),
 * the app behaves as it did before this existed.
 */

import { openTabBroadcast } from '@/lib/tab-broadcast';

const CHANNEL_NAME = 'become-auth';

export type AuthBroadcastType = 'signed-out' | 'signed-in';

export interface AuthBroadcast {
  readonly post: (type: AuthBroadcastType) => void;
  readonly close: () => void;
}

function isAuthBroadcastType(value: unknown): value is AuthBroadcastType {
  return value === 'signed-out' || value === 'signed-in';
}

function parseAuthMessage(data: unknown): { readonly type: AuthBroadcastType } | null {
  const type = (data as { type?: unknown } | null)?.type;
  return isAuthBroadcastType(type) ? { type } : null;
}

/**
 * Opens the channel and calls `onMessage` for every message another tab posts. Anything
 * that is not one of the two known types is ignored. Close the result when the owner unmounts.
 */
export function openAuthBroadcast(onMessage: (type: AuthBroadcastType) => void): AuthBroadcast {
  const channel = openTabBroadcast(CHANNEL_NAME, parseAuthMessage, ({ type }) => onMessage(type));
  return {
    post: (type) => channel.post({ type }),
    close: channel.close,
  };
}
