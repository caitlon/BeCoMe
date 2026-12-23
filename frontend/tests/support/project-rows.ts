/** Rows of the project list as far as paging reads them: an id and the cursor of its place. */
export const projectRows = (count: number, from = 0) =>
  Array.from({ length: count }, (_, i) => ({ id: `project-${from + i}`, cursor: `cursor-${from + i}` }));
