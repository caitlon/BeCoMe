// Tells the other tabs of this browser that the user left or deleted a project, or lost access
// to it, so that each of them erases its stored conversation about it. The main bundle
// reaches this through components/assistant/index.tsx, so nothing assistant-specific (API
// paths, locale strings) may be imported here.

import { openTabBroadcast, type TabBroadcast } from "@/lib/tab-broadcast";

const CHANNEL_NAME = "become-assistant";

// A project id is a UUID. Anything else is refused: the word "general" in its place would name
// the key of the general conversation.
const PROJECT_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function isProjectId(value: string): boolean {
  return PROJECT_ID.test(value);
}

interface ProjectLeft {
  readonly type: "project-left";
  readonly projectId: string;
}

function parseProjectLeft(data: unknown): ProjectLeft | null {
  const { type, projectId } = (data ?? {}) as Partial<Record<keyof ProjectLeft, unknown>>;
  if (type !== "project-left" || typeof projectId !== "string" || !isProjectId(projectId)) return null;
  return { type, projectId };
}

// The tab posts through the instance it listens on, because a tab must not act on its own
// message: a channel delivers to every instance but the one that posted, a second one in the
// same tab included.
let listening: TabBroadcast<ProjectLeft> | null = null;

/** Opens this tab's channel and calls `onLeft` for each project another tab reports. Returns the close. */
export function listenForProjectsLeft(onLeft: (projectId: string) => void): () => void {
  const channel = openTabBroadcast(CHANNEL_NAME, parseProjectLeft, ({ projectId }) => onLeft(projectId));
  listening = channel;
  return () => {
    channel.close();
    if (listening === channel) listening = null;
  };
}

/** Reports a project to the other tabs. Does nothing while this tab is not listening. */
export function announceProjectLeft(projectId: string): void {
  listening?.post({ type: "project-left", projectId });
}
