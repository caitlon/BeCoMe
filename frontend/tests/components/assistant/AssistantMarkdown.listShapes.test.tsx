import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from '@tests/utils';
import { AssistantMarkdown } from '@/components/assistant/AssistantMarkdown';
import '@/components/assistant/i18n';

// The shapes are shared with tests/unit/api/assistant/agent/test_checks_list_shapes.py, which
// asserts that the server's number check reads the same lists and reports the numbers listed for
// each shape (the numbers it reports with no grounding). A shape the panel renders differently
// from what the file says fails here, and the Python test is where the check's reading of it is
// pinned.
interface Shape {
  readonly id: string;
  readonly markdown: string;
  readonly ols: readonly { readonly start: number; readonly items: number }[];
  readonly uls?: number;
  readonly li: readonly string[];
  readonly p: readonly string[];
  readonly code: readonly string[];
  readonly text?: string;
}

const shapesFile = path.resolve(
  import.meta.dirname,
  '../../../../tests/shared/assistant_list_shapes.json',
);
const shapes: readonly Shape[] = JSON.parse(readFileSync(shapesFile, 'utf8')).shapes;

// Runs of spaces, tabs and line breaks collapse into one space, as the browser shows them. A
// no-break space inside the text stays one; at either end the trim takes it too (`# 1.<no-break
// space>` is listed as `1.`), so the shapes list no blank at the ends of a text.
const normalised = (text: string | null) => (text ?? '').replace(/[ \t\r\n]+/g, ' ').trim();

// What an item holds without the lists nested in it.
function ownText(item: Element): string {
  const copy = item.cloneNode(true) as Element;
  copy.querySelectorAll('ol, ul').forEach((nested) => nested.remove());
  return normalised(copy.textContent);
}

describe('AssistantMarkdown list shapes', () => {
  it('reads the shared file', () => {
    expect(shapes.length).toBeGreaterThan(40);
    expect(new Set(shapes.map((shape) => shape.id)).size).toBe(shapes.length);
  });

  it.each(shapes.map((shape) => [shape.id, shape] as const))(
    'renders %s as the shared file says',
    (_id, shape) => {
      const { container } = render(<AssistantMarkdown content={shape.markdown} messageId="m1" />);

      const lists = [...container.querySelectorAll('ol')].map((list) => ({
        start: Number(list.getAttribute('start') ?? '1'),
        items: list.querySelectorAll(':scope > li').length,
      }));
      expect(lists).toEqual(shape.ols);
      expect(container.querySelectorAll('ul')).toHaveLength(shape.uls ?? 0);
      expect([...container.querySelectorAll('li')].map(ownText)).toEqual(shape.li);
      const paragraphs = [...container.querySelectorAll('p')].filter(
        (paragraph) => !paragraph.closest('li'),
      );
      expect(paragraphs.map((paragraph) => normalised(paragraph.textContent))).toEqual(shape.p);
      const codes = [...container.querySelectorAll('code')];
      expect(codes.map((code) => normalised(code.textContent))).toEqual(shape.code);
      if (shape.text !== undefined) {
        expect(normalised(container.textContent)).toBe(shape.text);
      }
    },
  );
});
