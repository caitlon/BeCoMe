import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// The shapes are shared with tests/unit/api/assistant/agent/test_citation_shapes.py, which
// asserts that the server's citation check reads the numbers the panel draws as markers.
interface Shape {
  readonly id: string;
  readonly markdown: string;
  readonly sources: readonly number[];
  readonly markers: readonly number[];
}

const shapesFile = path.resolve(
  import.meta.dirname,
  '../../../../tests/shared/assistant_citation_shapes.json',
);
const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

// A known marker is an anchor, an unknown one is the first span of an <s>.
const drawn = (container: HTMLElement, selector: string) =>
  [...container.querySelectorAll(selector)].map((marker) => Number(marker.textContent?.slice(1, -1)));

const WRITTEN_AS_ANOTHER_SPELLING = [
  ['&#91;1&#93;', '[1]'],
  ['&lbrack;1&rbrack;', '[1]'],
  ['&lsqb;1]', '[1]'],
  ['[1&#93;', '[1]'],
  ['[&#49;]', '[1]'],
  ['[1&#48;]', '[10]'],
  ['&#x5B;99&#x5D;', '[99]'],
  ['[1\\]', '[1]'],
] as const;

const BLOCKS = [
  ['a paragraph', (shape: string) => `a ${shape} b`],
  ['a list item', (shape: string) => `- a ${shape} b`],
  ['bold', (shape: string) => `**a ${shape} b**`],
  ['italic', (shape: string) => `*a ${shape} b*`],
  ['a heading', (shape: string) => `## a ${shape} b`],
] as const;

describe('AssistantMarkdown citation shapes', () => {
  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThan(20);
    expect(new Set(shapes.map((shape) => shape.id)).size).toBe(shapes.length);
  });

  it.each(shapes.map((shape) => [shape.id, shape] as const))(
    'draws the markers of %s',
    (_id, shape) => {
      const { container } = render(
        <AssistantMarkdown content={shape.markdown} messageId="m1" sourceNumbers={shape.sources} />,
      );

      const known = shape.markers.filter((n) => shape.sources.includes(n));
      const unknown = shape.markers.filter((n) => !shape.sources.includes(n));
      expect(drawn(container, 'a')).toEqual(known);
      expect(drawn(container, 's > span:first-child')).toEqual(unknown);
    },
  );

  describe.each(BLOCKS)('in %s', (_block, wrap) => {
    it.each(WRITTEN_AS_ANOTHER_SPELLING)('shows %s as plain text %s', (written, shown) => {
      const { container } = render(
        <AssistantMarkdown content={wrap(written)} messageId="m1" sourceNumbers={[1]} />,
      );

      expect(container.querySelector('a, s')).toBeNull();
      expect(container.textContent?.trim()).toBe(`a ${shown} b`);
    });
  });

  // A blank written as a reference is trimmed at a line end like a typed one.
  it.each([
    ['a\n&#32;b', 'a\nb'],
    ['a\n&#9;b', 'a\nb'],
    ['a &#10; b', 'a\nb'],
    ['a &#13; b', 'a\rb'],
    ['a&#32;\nb', 'a\nb'],
    ['&amp;&#10; b', '&\nb'],
    ['**a**&#32;&#10;b', 'a\nb'],
    ['a\\\n&#32;b', 'a\nb'],
    ['a\\\n&#32;&amp; b', 'a\n& b'],
    ['&#91;&#32;1]', '[ 1]'],
    ['[1&Tab;]', '[1\t]'],
  ])('keeps the text of %j', (content, shown) => {
    const { container } = render(
      <AssistantMarkdown content={content} messageId="m1" sourceNumbers={[1]} />,
    );

    expect(container.querySelector('a, s')).toBeNull();
    expect(container.textContent).toBe(shown);
  });
});
