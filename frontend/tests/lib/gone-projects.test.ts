import { QueryObserver } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';

import { dropGoneProject, forgetProject } from '@/lib/gone-projects';
import { createQueryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';

const KEY = queryKeys.project('p1');

/** Reads the project into the cache and watches it, as an open page does. */
function openPage(client: ReturnType<typeof createQueryClient>) {
  client.setQueryData(KEY, 'project');
  return new QueryObserver(client, { queryKey: KEY, queryFn: () => 'project', staleTime: Infinity }).subscribe(() => {});
}

describe('gone projects', () => {
  it('keeps what an open page watches until the page goes', () => {
    const client = createQueryClient();
    const closePage = openPage(client);

    forgetProject(client, 'p1');
    expect(client.getQueryData(KEY)).toBe('project');

    closePage();
    dropGoneProject(client, 'p1');
    expect(client.getQueryData(KEY)).toBeUndefined();
  });

  it('leaves a project alone that is opened again after it was forgotten with no page open', () => {
    const client = createQueryClient();
    client.setQueryData(KEY, 'project');
    forgetProject(client, 'p1');
    expect(client.getQueryData(KEY)).toBeUndefined();

    openPage(client)();
    dropGoneProject(client, 'p1');

    expect(client.getQueryData(KEY)).toBe('project');
  });
});
