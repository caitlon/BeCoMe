// Finds the projects whose conversation this tab still holds although the user no longer
// belongs to them. A tab that was closed or discarded when a project was left or deleted heard
// nothing from the tab where that happened, and a removal by a project's admin posts no message
// to any tab of the member. The main bundle reaches this through components/assistant/index.tsx,
// so nothing assistant-specific (assistant API paths, locale strings) may be imported here.

import { readAllProjects } from "@/lib/all-projects";
import { NetworkError } from "@/lib/errors";
import { logger } from "@/lib/logger";
import { currentHistoryEpoch, storedProjectIdsOf } from "./history-storage";

/** How old the last look has to be for a return to the tab to ask for the list again. */
export const RETURN_LOOK_INTERVAL_MS = 5 * 60_000;

let lastLookAt = 0;

/**
 * The ids of the projects that had a conversation stored for this user when the project list was
 * asked for and are not in it. Asks for nothing when no project's conversation is stored, or when
 * the last look began less than `minAgeMs` ago. Returns nothing when the list cannot be read in
 * full, or arrives after the session that asked for it has ended.
 */
export async function projectsLeftMeanwhile(userId: string, minAgeMs = 0): Promise<string[]> {
  const stored = storedProjectIdsOf(userId);
  // The distance either way: a clock set back must not hold off the look at a session start.
  if (stored.length === 0 || Math.abs(Date.now() - lastLookAt) < minAgeMs) return [];
  lastLookAt = Date.now();
  const epoch = currentHistoryEpoch();
  let projects;
  try {
    projects = await readAllProjects();
  } catch (err) {
    // A tab is often back from sleep before the network is, so the next return asks again.
    if (err instanceof NetworkError) lastLookAt = 0;
    logger.debug("Project list for the stored conversations unavailable", {
      error: err instanceof Error ? err.message : String(err),
    });
    return [];
  }
  if (epoch !== currentHistoryEpoch()) return [];
  const listed = new Set(projects.map((project) => project.id));
  return stored.filter((projectId) => !listed.has(projectId));
}
