import { api } from "@/lib/api";
import type { ProjectListItem } from "@/types/api";

// Must not exceed the API's MAX_PAGE_SIZE (api/pagination.py): the API shortens a larger page,
// and the shortened page would look like the last one.
const PROJECT_LIST_LIMIT = 100;

// A bound on the requests one read can make, should the cursor never lead to a short page.
const MAX_PAGES = 50;

/**
 * Every project of the signed-in user, read page by page. Throws rather than returning part of
 * the list: when a page fails, when a full page has no cursor to continue from (an API older than
 * the cursor), and when page 50 is still full.
 */
export async function readAllProjects(): Promise<ProjectListItem[]> {
  const projects: ProjectListItem[] = [];
  let cursor: string | undefined;
  for (let pageCount = 1; pageCount <= MAX_PAGES; pageCount += 1) {
    const page = await api.getProjects({ limit: PROJECT_LIST_LIMIT, cursor });
    projects.push(...page);
    if (page.length < PROJECT_LIST_LIMIT) return projects;
    cursor = page[page.length - 1].cursor;
    if (!cursor) throw new Error("A full page of the project list has no cursor");
  }
  throw new Error("The project list is too long to read");
}
