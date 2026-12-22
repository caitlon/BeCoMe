import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// The shapes are shared with tests/unit/api/assistant/agent/test_checks_link_shapes.py, which
// asserts what the server's number check reports for each. Here the panel renders each shape, and
// its text must be `shown`: a link without its target, and nothing for an image.
interface Shape {
  readonly id: string;
  readonly markdown: string;
  readonly shown: string;
  readonly reported: readonly string[];
}

const shapesFile = path.resolve(
  import.meta.dirname,
  '../../../../tests/shared/assistant_link_shapes.json',
);
const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

describe('AssistantMarkdown link shapes', () => {
  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThanOrEqual(70);
    expect(new Set(shapes.map((shape) => shape.id)).size).toBe(shapes.length);
  });

  it.each(shapes.map((shape) => [shape.id, shape] as const))(
    'renders %s as the shared file says',
    (_id, shape) => {
      const { container } = render(<AssistantMarkdown content={shape.markdown} messageId="m1" />);

      expect(container.textContent?.trim()).toBe(shape.shown);
    },
  );
});
