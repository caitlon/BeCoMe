// @vitest-environment node
import { describe, it, expect } from 'vitest';
import { Suspense, type ComponentType } from 'react';
import { prerender } from 'react-dom/static';
import { lazyPage } from '@/lib/lazy-page';

async function serverRender(Page: ComponentType) {
  const errors: unknown[] = [];
  const { prelude } = await prerender(
    <Suspense fallback={<p>loading</p>}>
      <Page />
    </Suspense>,
    {
      onError: (error) => {
        errors.push(error);
      },
    },
  );
  return { html: await new Response(prelude).text(), errors };
}

describe('lazyPage in a server render', () => {
  it('still throws a page that fails after another one loaded', async () => {
    expect(typeof document).toBe('undefined');
    const Loaded = lazyPage(() => Promise.resolve({ default: () => <p>first page</p> }));
    const error = new Error('chunk gone');
    const Failing = lazyPage(() => Promise.reject(error));

    expect((await serverRender(Loaded)).html).toContain('first page');
    expect((await serverRender(Failing)).errors).toEqual([error]);
  });
});
