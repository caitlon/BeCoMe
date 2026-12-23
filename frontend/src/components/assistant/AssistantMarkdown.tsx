import {
  Children,
  Fragment,
  createContext,
  createElement,
  useContext,
  useMemo,
  type HTMLAttributes,
  type ReactNode,
} from "react";
import Markdown, { type Components } from "react-markdown";
import { useTranslation } from "react-i18next";
import { keepDecodedTextApart } from "./citation-source";
import { sourceAnchorId } from "./message-shape";

// No a, img, table, blockquote or pre: with `unwrapDisallowed` the text of a dropped
// element still shows, so a link comes out as plain text and nothing in an answer can
// point the browser at another address. The h1-h6 elements are allowed only to be
// re-rendered as a bold paragraph (see HEADINGS): left out, a heading would unwrap to a
// bare text node that skips the citation handling and runs into the block after it.
const HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"] as const;
const ALLOWED_ELEMENTS = ["p", "strong", "em", "ul", "ol", "li", "code", "br", ...HEADINGS];
// At most three digits, as in the server's citation check: a longer number, a year for example, is
// a value.
const CITATION = /\[([1-9]\d{0,2})\]/g;
const REMARK_PLUGINS = [keepDecodedTextApart];
// A reference-style definition ("[1]: url") starts a line, behind any quote or list markers, and
// markdown trims spaces inside its label. Markdown would swallow the definition and turn every
// "[1]" in the answer into a link reference, which loses the brackets.
const LEADING_MARKERS = /^(?:[ \t]*(?:>|[-*+]|\d+[.)]))*[ \t]*/;
const NUMERIC_LABEL = /^\[[ \t]*[1-9]\d*[ \t]*\]:/;
const ESCAPED_BRACKET = String.raw`\[`;
const FENCE = /^ {0,3}(`{3,}(?=[^`]*$)|~{3,})/;
// Any line with four leading spaces or a tab is taken for code, a list continuation included.
const INDENTED_CODE = /^(?: {4}|\t)/;
const CITE_BASE = "mx-0.5 rounded border px-1 align-[1px] text-[11px] font-semibold text-muted-foreground";
const CITE_CLASS = `${CITE_BASE} no-underline cursor-pointer`;
// Its own list: `no-underline` would beat the line-through the <s> brings along.
const UNKNOWN_CITE_CLASS = `${CITE_BASE} line-through opacity-60`;

interface CitationContextValue {
  /** Undefined while the sources are not known: the marker stays plain text. */
  readonly known?: ReadonlySet<number>;
  readonly messageId: string;
  readonly onCite?: (n: number) => void;
}

const CitationContext = createContext<CitationContextValue>({ messageId: "" });

function Citation({ digits }: { readonly digits: string }) {
  const { t } = useTranslation("assistant");
  const { known, messageId, onCite } = useContext(CitationContext);
  const n = Number(digits);

  if (!known) return <>[{digits}]</>;
  if (!known.has(n)) {
    return (
      <s className={UNKNOWN_CITE_CLASS}>
        <span>[{digits}]</span>
        <span className="sr-only"> ({t("message.noSuchSource")})</span>
      </s>
    );
  }
  return (
    <a
      href={`#${sourceAnchorId(messageId, n)}`}
      className={CITE_CLASS}
      onClick={(event) => {
        event.preventDefault();
        onCite?.(n);
      }}
    >
      [{digits}]
    </a>
  );
}

function withCitations(children: ReactNode): ReactNode {
  // Children.map keys the elements the callback returns by position itself.
  return Children.map(children, (child) => {
    if (typeof child !== "string") return child;
    const pieces: ReactNode[] = [];
    let end = 0;
    for (const match of child.matchAll(CITATION)) {
      if (match.index > end) pieces.push(<Fragment key={`t${end}`}>{child.slice(end, match.index)}</Fragment>);
      pieces.push(<Citation key={`c${match.index}`} digits={match[1]} />);
      end = match.index + match[0].length;
    }
    if (end < child.length) pieces.push(<Fragment key={`t${end}`}>{child.slice(end)}</Fragment>);
    return <Fragment>{pieces}</Fragment>;
  });
}

function escapeDefinition(line: string): string {
  const rest = line.replace(LEADING_MARKERS, "");
  if (!NUMERIC_LABEL.test(rest)) return line;
  return line.slice(0, line.length - rest.length) + ESCAPED_BRACKET + rest.slice(1);
}

// Escaping the opening bracket makes the line plain text, so no definition exists and
// the "[n]" in it is a citation like any other. Top-level fenced and indented code is left as
// written; code inside lists and quotes is only approximated.
// The server reads answers the same way to decide which numbers are list numbering: the Python
// port is in api/assistant/agent/list_numbering.py (_neutralise_definitions). A change here must
// be made there too. The shapes of tests/shared/assistant_list_shapes.json pin on both sides the
// blanks and the zero of the label, the quote prefix, the `-`, `*` and `+` bullets, the `.` and `)`
// ordered markers, tilde fences, the length of a closing fence and the four-space and tab indented
// code. The same-mark close is pinned on this side by the shapes and on the server by
// tests/unit/api/assistant/agent/test_list_numbering.py. The reader's rules for quote marks and
// tabs have no counterpart here and are pinned there too.
function neutraliseDefinitions(content: string): string {
  let fence: string | undefined;
  return content
    .split("\n")
    .map((line) => {
      const run = FENCE.exec(line)?.[1];
      if (fence) {
        if (line.trim() === run && run.length >= fence.length && run.startsWith(fence[0])) fence = undefined;
        return line;
      }
      if (run) fence = run;
      return run || INDENTED_CODE.test(line) ? line : escapeDefinition(line);
    })
    .join("\n");
}

type CitingTag = "p" | "li" | "strong" | "em";

// Built once at module level: an override whose identity changes between renders
// makes React remount every element it renders, which drops the focus of a
// clicked citation and would rebuild a streamed answer on every token.
const citing = (Tag: CitingTag, className?: string) =>
  // react-markdown v10 passes the hast `node` to every override; it is dropped
  // here so it never reaches the DOM element as an unknown attribute.
  function Citing({ node: _node, children, ...props }: HTMLAttributes<HTMLElement> & { node?: unknown }) {
    return createElement(Tag, className ? { ...props, className } : props, withCitations(children));
  };

// A heading is a bold paragraph, never a heading element: a document outline inside a
// chat bubble would add landmarks to the page that the answer has no business making.
const HeadingParagraph = citing("p", "font-semibold");

const COMPONENTS: Components = {
  p: citing("p"),
  li: citing("li"),
  strong: citing("strong"),
  em: citing("em"),
  ...Object.fromEntries(HEADINGS.map((tag) => [tag, HeadingParagraph])),
};

export interface AssistantMarkdownProps {
  readonly content: string;
  readonly messageId: string;
  /**
   * Numbers of the sources this answer really has; any other [n] is struck through.
   * An empty list or undefined renders every [n] as plain text: undefined while the sources
   * are not known yet, an empty list when the answer has none (hidden by the server, or none
   * found), where a [n] is a value, not a citation.
   */
  readonly sourceNumbers?: readonly number[];
  readonly onCite?: (n: number) => void;
}

/**
 * Renders one assistant answer from an allowlist of elements. Raw HTML is shown as
 * text: react-markdown never parses it into elements without rehype-raw, which is
 * deliberately absent. A `[n]` marker in the text of a paragraph, heading, list item, bold or
 * italic run becomes our own element: an in-page anchor when the sources are known and
 * include n, a struck-through marker when they do not, plain text while they are unknown or empty.
 * A "[n]: url" line is shown as text, so it cannot turn the markers into markdown links.
 */
export function AssistantMarkdown({ content, messageId, sourceNumbers, onCite }: AssistantMarkdownProps) {
  // Without any source a [n] cannot be a citation, so it is left as written.
  const known = useMemo(() => (sourceNumbers?.length ? new Set(sourceNumbers) : undefined), [sourceNumbers]);
  const citation = useMemo(() => ({ known, messageId, onCite }), [known, messageId, onCite]);
  const text = useMemo(() => neutraliseDefinitions(content), [content]);

  return (
    <CitationContext value={citation}>
      {/* No rehype-raw here, so raw HTML stays text; adding one parses HTML into elements,
          so it must be paired with rehype-sanitize. */}
      <Markdown
        remarkPlugins={REMARK_PLUGINS}
        allowedElements={ALLOWED_ELEMENTS}
        unwrapDisallowed
        components={COMPONENTS}
      >
        {text}
      </Markdown>
    </CitationContext>
  );
}
