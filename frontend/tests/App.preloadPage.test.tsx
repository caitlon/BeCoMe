import { beforeEach, describe, expect, it, vi } from 'vitest';

const loaded = vi.hoisted(() => new Set<string>());
vi.mock('@/pages/CaseStudy', () => {
  loaded.add('CaseStudy');
  return { default: () => null };
});
vi.mock('@/pages/Projects', () => {
  loaded.add('Projects');
  return { default: () => null };
});
vi.mock('@/pages/NotFound', () => {
  loaded.add('NotFound');
  return { default: () => null };
});

describe('preloadPage', () => {
  beforeEach(() => {
    vi.resetModules();
    loaded.clear();
  });

  it.each([
    ['/case-study/budget', 'CaseStudy'],
    ['/projects/', 'Projects'],
    ['/nowhere/at/all', 'NotFound'],
  ])('loads the page of %s and no other', async (pathname, page) => {
    const { preloadPage } = await import('@/App');

    await preloadPage(pathname);

    expect([...loaded]).toEqual([page]);
  });
});
