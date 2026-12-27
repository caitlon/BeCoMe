import type { QueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/queryKeys";

// Projects deleted or left whose cache a page still has to drop. Outside the pages: one can be
// left and opened anew while the request runs.
const goneProjects = new WeakMap<QueryClient, Set<string>>();

/**
 * Drops a deleted or left project from the cache and has the list of projects read again.
 *
 * What a page on screen still watches stays until `dropGoneProject`: that page would ask for the
 * project anew at once.
 */
export function forgetProject(queryClient: QueryClient, projectId: string): void {
  const queryKey = queryKeys.project(projectId);
  // What nothing watches goes at once: a page left while the request ran may never be opened
  // again, and only its unmount would drop the rest.
  queryClient.removeQueries({ queryKey, type: "inactive" });
  // Only for a page still on screen: a person invited again keeps what is read then.
  if (queryClient.getQueryCache().findAll({ queryKey }).length > 0) {
    goneProjects.set(queryClient, (goneProjects.get(queryClient) ?? new Set<string>()).add(projectId));
  }
  void queryClient.invalidateQueries({ queryKey: queryKeys.projects, exact: true });
}

/** Whether a page on screen still shows a project that was forgotten. */
export function isGoneProject(queryClient: QueryClient, projectId: string): boolean {
  return goneProjects.get(queryClient)?.has(projectId) ?? false;
}

/** Drops the rest of a forgotten project. Called as its page goes. */
export function dropGoneProject(queryClient: QueryClient, projectId: string): void {
  if (goneProjects.get(queryClient)?.delete(projectId)) {
    queryClient.removeQueries({ queryKey: queryKeys.project(projectId) });
  }
}
