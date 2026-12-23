// The sessionStorage key of an assistant conversation, and the removal of one project's
// conversation, of all of them, or of all but one user's. Kept apart from useAssistantChat.ts
// on purpose: the main bundle reaches these removals through components/assistant/index.tsx
// (the project page and the project list through the gated hook useForgetAssistantProject,
// sign-out and sign-in through the listeners it registers), and useAssistantChat belongs to
// the lazy assistant chunk, which a build without VITE_ASSISTANT_ENABLED must not contain.
// Nothing assistant-specific (API paths, locale strings) may be imported here.

const STORAGE_BASE = "assistant-chat";
/**
 * sessionStorage keys are `${STORAGE_PREFIX}:${userId}:${projectId ?? "general"}`. The
 * version is bumped when the stored shape changes, e.g. SourceRef; a key of an older
 * version is never read, and sign-out and sign-in still remove it.
 */
export const STORAGE_PREFIX = `${STORAGE_BASE}:v1`;

// Bumped per key by removeAssistantProjectHistory(). A thread remembers the value of its
// key it was loaded under and stops writing once that value is out of date, so a removal
// cannot be undone by a thread that is still mounted for that project (the panel keeps the
// project it was opened for while the page navigates away).
const keyGenerations = new Map<string, number>();

// Bumped by clearAssistantHistory(). A thread remembers the value it was loaded
// under and stops writing once that value is out of date, so a sign-out cannot be
// undone by a hook that is still mounted when it happens.
let historyEpoch = 0;

// The user of this tab's last sign-in, until a sign-out. The listener for a project left in
// another tab reads it from here, not through useAuth: a consumer of the session outside the
// page's Suspense boundary makes React discard the server HTML of a prerendered page whose
// chunk has not loaded when the session arrives.
let signedInUser: string | undefined;

export function storageKeyFor(userId: string, projectId: string | null): string {
  return `${STORAGE_PREFIX}:${userId}:${projectId ?? "general"}`;
}

export function generationOf(key: string): number {
  return keyGenerations.get(key) ?? 0;
}

export function currentHistoryEpoch(): number {
  return historyEpoch;
}

export function signedInUserId(): string | undefined {
  return signedInUser;
}

/**
 * Removes one project's conversation of one user, for leaving, deleting or losing access to
 * the project (a 404 from the project page or the assistant feed).
 */
export function removeAssistantProjectHistory(userId: string, projectId: string): void {
  const key = storageKeyFor(userId, projectId);
  keyGenerations.set(key, generationOf(key) + 1);
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // Nothing was stored that could be removed.
  }
}

function removeConversationsExcept(isKept: (key: string) => boolean): void {
  try {
    const storage = window.sessionStorage;
    const keys: string[] = [];
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key?.startsWith(`${STORAGE_BASE}:`) && !isKept(key)) keys.push(key);
    }
    keys.forEach((key) => storage.removeItem(key));
  } catch {
    // Nothing was stored that could be cleared.
  }
}

/** Removes the conversations of every user and project, for sign-out. */
export function clearAssistantHistory(): void {
  signedInUser = undefined;
  historyEpoch += 1;
  removeConversationsExcept(() => false);
}

/**
 * Removes every stored conversation that is not this user's under the current version, for
 * sign-in: a tab that was not open when another account's session ended still holds that
 * account's. The history epoch stays, so the user's own mounted thread goes on writing.
 */
export function keepAssistantHistoryOf(userId: string): void {
  signedInUser = userId;
  const own = `${STORAGE_PREFIX}:${userId}:`;
  removeConversationsExcept((key) => key.startsWith(own));
}
