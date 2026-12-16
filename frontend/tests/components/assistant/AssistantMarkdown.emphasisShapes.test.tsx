import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// The shapes are shared with tests/unit/api/assistant/agent/test_checks_emphasis_shapes.py, which
// asserts the numbers the server's number check reports for each shape (with no grounding). Here
// the panel renders each shape: `bare` when no text node holds an underscore beside a digit (the
// underscores were emphasis marks, so the number is shown with none), `underscore` when one does.
// A shape the panel renders differently from what the file says fails here, and the Python test
// is where the check's reading of it is pinned.
interface Shape {
  readonly id: string;
  readonly markdown: string;
  readonly shown: 'bare' | 'underscore';
  readonly reported: readonly string[];
}

const shapesFile = path.resolve(
  import.meta.dirname,
  '../../../../tests/shared/assistant_emphasis_shapes.json',
);
const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

// The text nodes of the rendered answer, one string each: an emphasis element ends a text node,
// so a number inside one is its own node and an underscore of a mark is no part of it.
function textNodes(root: Element): string[] {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const found: string[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    found.push(node.nodeValue ?? '');
  }
  return found;
}

// An underscore before a digit (a minus sign between them counts) or after one (a dot between
// them counts: `3._`).
const UNDERSCORE_BESIDE_A_DIGIT = /_[-\u2212]?\d|\d\.?_/;

describe('AssistantMarkdown emphasis shapes', () => {
  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThanOrEqual(15);
    expect(new Set(shapes.map((shape) => shape.id)).size).toBe(shapes.length);
  });

  it('holds both kinds of shape, and every bare shape is reported', () => {
    expect(new Set(shapes.map((shape) => shape.shown))).toEqual(new Set(['bare', 'underscore']));
    for (const shape of shapes.filter((each) => each.shown === 'bare')) {
      expect(shape.reported.length, shape.id).toBeGreaterThan(0);
    }
  });

  it.each(shapes.map((shape) => [shape.id, shape] as const))(
    'renders %s as the shared file says',
    (_id, shape) => {
      const { container } = render(<AssistantMarkdown content={shape.markdown} messageId="m1" />);

      const beside = textNodes(container).some((text) => UNDERSCORE_BESIDE_A_DIGIT.test(text));
      expect(beside).toBe(shape.shown === 'underscore');
    },
  );
});
