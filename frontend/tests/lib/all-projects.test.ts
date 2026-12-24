import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readAllProjects } from '@/lib/all-projects';
import { projectRows } from '@tests/support/project-rows';

const getProjects = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api', () => ({ api: { getProjects } }));

const answerWith = (...pages: ReturnType<typeof projectRows>[]) =>
  pages.forEach((page) => getProjects.mockResolvedValueOnce(page));

describe('readAllProjects', () => {
  beforeEach(() => {
    getProjects.mockReset();
  });

  it('follows the cursor of the last row, page after page, until a page is short', async () => {
    answerWith(projectRows(100), projectRows(100, 100), projectRows(3, 200));

    await expect(readAllProjects()).resolves.toEqual(projectRows(203));

    expect(getProjects.mock.calls).toEqual([
      [{ limit: 100 }],
      [{ limit: 100, cursor: 'cursor-99' }],
      [{ limit: 100, cursor: 'cursor-199' }],
    ]);
  });

  it('ends an exactly full list with an empty page', async () => {
    answerWith(projectRows(100), []);

    await expect(readAllProjects()).resolves.toHaveLength(100);

    expect(getProjects).toHaveBeenCalledTimes(2);
  });

  it('throws, returning no part of the list, when a later page fails', async () => {
    answerWith(projectRows(100));
    getProjects.mockRejectedValueOnce(new Error('offline'));

    await expect(readAllProjects()).rejects.toThrow('offline');
  });

  it('throws on a full page that has no cursor to continue from', async () => {
    getProjects.mockResolvedValue(projectRows(100).map(({ id }) => ({ id })));

    await expect(readAllProjects()).rejects.toThrow('cursor');

    expect(getProjects).toHaveBeenCalledOnce();
  });

  it('reads up to 50 pages', async () => {
    answerWith(...Array.from({ length: 49 }, (_, i) => projectRows(100, i * 100)), projectRows(99, 4900));

    await expect(readAllProjects()).resolves.toHaveLength(4999);
  });

  it('throws when page 50 is still full', async () => {
    getProjects.mockResolvedValue(projectRows(100));

    await expect(readAllProjects()).rejects.toThrow('too long');

    expect(getProjects).toHaveBeenCalledTimes(50);
  });
});
