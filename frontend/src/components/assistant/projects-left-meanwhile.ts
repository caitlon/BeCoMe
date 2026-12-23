// Finds the projects whose conversation this tab still holds although the user no longer
// belongs to them: a tab that was closed or discarded when a project was left or deleted heard
// nothing from the tab where that happened. The main bundle reaches this through
// components/assistant/index.tsx, so nothing assistant-specific (assistant API paths, locale
// strings) may be imported here.

import { api } from "@/lib/api";
import { logger } from "@/lib/logger";
import { currentHistoryEpoch, storedProjectIdsOf } from "./history-storage";

// Must not exceed the API's MAX_PAGE_SIZE (api/pagination.py): the API shortens a larger page,
// and the shortened list would look complete.
const PROJECT_LIST_LIMIT = 100;

/**
 * The ids of the projects that had a conversation stored for this user when the project list was
 * asked for and are not in it. Asks for nothing when no project's conversation is stored, and
 * returns nothing when the list may be incomplete, cannot be read, or arrives after the session
 * that asked for it has ended.
 */
export async function projectsLeftMeanwhile(userId: string): Promise<string[]> {
  const stored = storedProjectIdsOf(userId);
  if (stored.length === 0) return [];
  const epoch = currentHistoryEpoch();
  let projects;
  try {
    projects = await api.getProjects({ limit: PROJECT_LIST_LIMIT });
  } catch (err) {
    logger.debug("Project list for the stored conversations unavailable", {
      error: err instanceof Error ? err.message : String(err),
    });
    return [];
  }
  if (epoch !== currentHistoryEpoch() || projects.length >= PROJECT_LIST_LIMIT) return [];
  const listed = new Set(projects.map((project) => project.id));
  return stored.filter((projectId) => !listed.has(projectId));
}
