import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// The shapes are shared with TestInvisibleReferences in
// tests/unit/api/assistant/agent/test_service.py, which asserts that the server writes each
// `answer` as `shown`. Here the panel renders `shown`, and its text must hold nothing that renders
// as nothing.
interface Shape {
  readonly id: string;
  readonly shown: string;
  readonly rendered: string;
}

const shapesFile = path.resolve(
  import.meta.dirname,
  '../../../../tests/shared/assistant_invisible_references.json',
);
const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

// Format characters, variation selectors and the combining grapheme joiner.
const INVISIBLE = /[\p{Cf}\uFE00-\uFE0F\u034F]/u;

describe('AssistantMarkdown invisible references', () => {
  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThanOrEqual(15);
    expect(new Set(shapes.map((shape) => shape.id)).size).toBe(shapes.length);
  });

  it.each(shapes.map((shape) => [shape.id, shape] as const))(
    'renders %s without invisible characters',
    (_id, shape) => {
      const { container } = render(<AssistantMarkdown content={shape.shown} messageId="m1" />);

      expect(container.textContent).not.toMatch(INVISIBLE);
      expect(container.textContent?.trim()).toBe(shape.rendered);
    },
  );
});
