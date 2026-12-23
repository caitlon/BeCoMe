import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// The shapes are shared with tests/unit/api/assistant/agent/test_checks_sign_shapes.py, which
// asserts the numbers the server's number check reports for each shape, with their signs. Here the
// panel renders each shape and its text must be `shown`, the text those signs were read from. A
// shape the panel renders differently from what the file says fails here.
interface Shape {
  readonly id: string;
  readonly markdown: string;
  readonly shown: string;
  readonly reported: readonly string[];
}

const shapesFile = path.resolve(
  import.meta.dirname,
  '../../../../tests/shared/assistant_sign_shapes.json',
);
const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

describe('AssistantMarkdown sign shapes', () => {
  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThanOrEqual(50);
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
