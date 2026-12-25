import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// tests/shared/assistant_{link,reference,sign}_shapes.json are shared with
// tests/unit/api/assistant/agent/test_checks_{link,reference,sign}_shapes.py, which assert what the
// server's number check reports for each shape. Here the panel renders each shape, and its text must
// be `shown`, the text the check reads those numbers and their signs in: a link without its target,
// and nothing for an image.
interface Shape {
  readonly id: string;
  readonly markdown: string;
  readonly shown: string;
  readonly reported: readonly string[];
}

describe.each([
  ['link', 70],
  ['reference', 60],
  ['sign', 50],
] as const)('AssistantMarkdown %s shapes', (kind, atLeast) => {
  const shapesFile = path.resolve(
    import.meta.dirname,
    `../../../../tests/shared/assistant_${kind}_shapes.json`,
  );
  const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThanOrEqual(atLeast);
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
