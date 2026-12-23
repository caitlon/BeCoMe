// The sessionStorage key of an assistant conversation, the projects a user has one of, and the
// removal of one project's conversation, of all of them, or of all but one user's. Kept apart
// from useAssistantChat.ts on purpose: the main bundle reaches these through
// components/assistant/index.tsx (the project page and the project list through the gated hook
// useForgetAssistantProject, sign-out and sign-in through the listeners it registers), and
// useAssistantChat belongs to the lazy assistant chunk, which a build without
// VITE_ASSISTANT_ENABLED must not contain. Nothing assistant-specific (API paths, locale
// strings) may be imported here.

import { isProjectId } from "./project-left-broadcast";

const STORAGE_BASE = "assistant-chat";
/**
 * sessionStorage keys are `${STORAGE_PREFIX}:${userId}:${projectId ?? "general"}`. The
 * version is bumped when the stored shape changes, e.g. SourceRef; a key of an older
 * version is never read, and sign-out and sign-in still remove it.
 */
export const STORAGE_PREFIX = `${STORAGE_BASE}:v1`;

// Bumped per project by removeAssistantProjectHistory(). A thread remembers the value for
// its key's project it was loaded under and stops writing once that value is out of date, so
// a removal cannot be undone by a thread that is still mounted for that project (the panel
// keeps the project it was opened for while the page navigates away).
const projectGenerations = new Map<string, number>();

// Bumped by clearAssistantHistory(). A thread remembers the value it was loaded
// under and stops writing once that value is out of date, so a sign-out cannot be
// undone by a hook that is still mounted when it happens.
let historyEpoch = 0;

export function storageKeyFor(userId: string, projectId: string | null): string {
  return `${STORAGE_PREFIX}:${userId}:${projectId ?? "general"}`;
}

export function generationOf(key: string): number {
  // The last part of a key is its project id, a UUID, which holds no colon.
  return projectGenerations.get(key.slice(key.lastIndexOf(":") + 1)) ?? 0;
}

export function currentHistoryEpoch(): number {
  return historyEpoch;
}

/**
 * Removes one project's conversations, for leaving, deleting or losing access to the project
 * (a 404 from the project page or the assistant feed). It goes by the project alone, so it
 * also works before the session is known: a tab holds only its own user's conversations,
 * since sign-in removes the others.
 */
export function removeAssistantProjectHistory(projectId: string): void {
  projectGenerations.set(projectId, (projectGenerations.get(projectId) ?? 0) + 1);
  removeConversationsExcept((key) => !key.endsWith(`:${projectId}`));
}

// Every stored conversation, of any user and version. Throws where storage is blocked.
function conversationKeys(): string[] {
  const storage = window.sessionStorage;
  const keys: string[] = [];
  for (let i = 0; i < storage.length; i += 1) {
    const key = storage.key(i);
    if (key?.startsWith(`${STORAGE_BASE}:`)) keys.push(key);
  }
  return keys;
}

/** The projects this user has a conversation of in this tab. */
export function storedProjectIdsOf(userId: string): string[] {
  const own = `${STORAGE_PREFIX}:${userId}:`;
  try {
    return conversationKeys()
      .filter((key) => key.startsWith(own))
      .map((key) => key.slice(own.length))
      .filter(isProjectId);
  } catch {
    return [];
  }
}

function removeConversationsExcept(isKept: (key: string) => boolean): void {
  try {
    conversationKeys()
      .filter((key) => !isKept(key))
      .forEach((key) => window.sessionStorage.removeItem(key));
  } catch {
    // Nothing was stored that could be cleared.
  }
}

/** Removes the conversations of every user and project, for sign-out. */
export function clearAssistantHistory(): void {
  historyEpoch += 1;
  removeConversationsExcept(() => false);
}

/**
 * Removes every stored conversation that is not this user's under the current version, for
 * sign-in: a tab that was not open when another account's session ended still holds that
 * account's. The history epoch stays, so the user's own mounted thread goes on writing.
 */
export function keepAssistantHistoryOf(userId: string): void {
  const own = `${STORAGE_PREFIX}:${userId}:`;
  removeConversationsExcept((key) => key.startsWith(own));
}
