/** The parts of the markdown reader's state that the handlers below touch. */
interface Point {
  readonly line: number;
  readonly column: number;
  readonly offset: number;
}

interface Token {
  readonly start: Point;
  readonly end: Point;
}

interface Node {
  readonly type: string;
  value?: string;
  children?: Node[];
  position?: { start: Point; end?: Point };
}

interface Reader {
  readonly stack: Node[];
}

const BLANK = /^[\t\n\r ]+$/;
// Text nodes that the next piece of text must not join.
const closed = new WeakSet<Node>();

const point = ({ line, column, offset }: Point): Point => ({ line, column, offset });

function siblingsOf(reader: Reader): Node[] {
  return reader.stack[reader.stack.length - 1].children ?? [];
}

function openText(this: Reader, token: Token) {
  const node: Node = { type: "text", value: "", position: { start: point(token.start) } };
  siblingsOf(this).push(node);
  this.stack.push(node);
}

function enterData(this: Reader, token: Token) {
  const siblings = siblingsOf(this);
  const tail = siblings[siblings.length - 1];
  if (tail?.type === "text" && !closed.has(tail)) this.stack.push(tail);
  else openText.call(this, token);
}

function exitReference(this: Reader, token: Token) {
  const node = this.stack.pop();
  if (!node?.position) return;
  node.position.end = point(token.end);
  // A blank cannot help to spell a marker, and in a node of its own it would escape the
  // trimming of blanks at line ends, so it joins the text before it.
  const siblings = siblingsOf(this);
  const before = siblings[siblings.length - 2];
  if (!BLANK.test(node.value ?? "")) closed.add(node);
  else if (before?.type === "text") {
    siblings.pop();
    before.value = `${before.value}${node.value}`;
    if (before.position) before.position.end = node.position.end;
    closed.delete(before);
  }
}

const EXTENSION = {
  enter: { characterEscape: openText, characterReference: openText, data: enterData },
  exit: { characterReference: exitReference },
};

/**
 * A remark plugin that leaves a decoded character in a text node of its own. The server looks for
 * citations in the answer as it is written, where a bracket or a digit written as a reference, or
 * a "\]", makes none, and the reader would otherwise join it to the text around it, where it reads
 * as a marker. After an escape the text goes on in the same node, so that "\[1]" stays a marker.
 */
export function keepDecodedTextApart(this: { data(): object }) {
  const data: { fromMarkdownExtensions?: unknown[] } = this.data();
  (data.fromMarkdownExtensions ??= []).push(EXTENSION);
}
