"""Tests for the reader of list numbering, which says what the number check takes out of an answer.

No network and no database. The reader (``list_numbering.break_ranges``) says which characters of
an answer are numbers the chat panel shows as list numbering, so that the number check does not
read them as quantities: the marker of an item and the spaces after it, and the number a title
starts with. Each row gives an answer and the same answer with every range the reader breaks
replaced by ``#``, so the row shows what is read as numbering (``#``), what is a number the check
reads as it stands (``3.#``, the digits kept, only the blanks after them broken) and what is no
marker at all (the text unchanged).
"""

import re
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from markdown_it.token import Token
from markdown_it.utils import EnvType

from api.assistant.agent import list_numbering
from tests.shared.timing import assert_linear_time

# A Czech ordinal as the number check's pattern sees it, cut down to what the rows need.
_ORDINAL = re.compile(r"[0-9]{1,2}\. (?:kv\u011btna|kroku)")
# A dotted date as the number check's pattern sees it, cut down to what the rows need.
_DATE = re.compile(r"[0-9]{1,2}\. [0-9]{1,2}\. [0-9]{4}")


def _broken(text):
    """Show the answer with each range the reader breaks replaced by ``#``."""
    pieces = []
    end = 0
    for start, stop in list_numbering.break_ranges(text, _ORDINAL, _DATE):
        pieces.append(text[end:start])
        pieces.append("#")
        end = stop
    pieces.append(text[end:])
    return "".join(pieces)


def _case(name, answer, expected):
    """Build a row: the answer, and the answer with the broken ranges shown."""
    return pytest.param(answer, expected, id=name)


# fmt: off
_CORE = [
    # A list's first item shows its own number, and the items after it show the panel's count.
    _case("a-first-item-of-one", "1. A", "#A"),
    _case("items-that-count-up", "1. A\n2. B\n3. C", "#A\n#B\n#C"),
    _case("a-later-item-written-with-a-number-off-its-place", "1. A\n2. B\n42. C", "#A\n#B\n42.#C"),
    _case("one-on-every-line", "1. A\n1. B\n1. C", "#A\n#B\n#C"),
    _case("more-than-one-blank-after-the-marker", "1.   A", "#A"),
    _case("a-closing-bracket", "1) A\n2) B", "#A\n#B"),
    _case("an-item-with-nothing-after-the-marker", "1.\n2. x", "#\n#x"),
    _case("a-tab-after-the-marker", "1.\tA\n2.\tB", "#A\n#B"),
    _case("leading-zeros", "01. A\n02. B", "#A\n#B"),
    _case("windows-line-endings", "1. A\r\n2. B\r\n\r\nText.\r\n\r\n3. C",
          "#A\r\n#B\r\n\r\nText.\r\n\r\n#C"),
    # A first number other than 1 is data unless it goes on an earlier list of the same place.
    _case("a-list-that-opens-above-one", "3. A\n4. B", "3.#A\n#B"),
    _case("a-list-that-opens-at-zero", "0. A\n1. B", "0.#A\n#B"),
    _case("a-year-at-the-start-of-a-line", "2027. Budget", "2027.#Budget"),
    _case("a-nine-digit-number", "999999999. A", "999999999.#A"),
    _case("a-ten-digit-number-is-no-marker", "1234567890. A", "1234567890. A"),
    _case("a-list-that-goes-on-after-a-paragraph", "1. A\n2. B\n\nText.\n\n3. C",
          "#A\n#B\n\nText.\n\n#C"),
    _case("a-list-that-restarts-at-the-last-number", "1. A\n2. B\n\nText.\n\n2. C",
          "#A\n#B\n\nText.\n\n#C"),
    _case("a-list-that-opens-above-where-the-last-ended", "1. A\n2. B\n\nText.\n\n7. C",
          "#A\n#B\n\nText.\n\n7.#C"),
    _case("a-reported-opening-moves-no-chain", "7. A\n\nText.\n\n8. B", "7.#A\n\nText.\n\n8.#B"),
    _case("another-closing-mark-goes-on-the-list", "1. A\n2) B\n3. C", "#A\n#B\n#C"),
    # A place is the number of quotes and the number of items around a list.
    _case("a-nested-list-returns-to-the-outer-one", "1. A\n   1. X\n   2. Y\n2. B",
          "#A\n   #X\n   #Y\n#B"),
    _case("a-nested-list-that-goes-on-after-text", "- A\n  1. X\n  2. Y\n\nText\n\n- B\n\n  3. Z",
          "- A\n  #X\n  #Y\n\nText\n\n- B\n\n  #Z"),
    _case("a-quote-has-a-chain-of-its-own", "1. A\n2. B\n\n> 3. C", "#A\n#B\n\n> 3.#C"),
    _case("a-quoted-list", "> 1. A\n> 2. B", "> #A\n> #B"),
    _case("two-quotes-deep-have-a-chain-of-their-own", "> 1. A\n> 2. B\n\n> > 3. C",
          "> #A\n> #B\n\n> > 3.#C"),
    _case("an-item-has-a-chain-of-its-own", "1. A\n2. B\n\n- 3. C", "#A\n#B\n\n- 3.#C"),
    _case("two-items-deep-have-a-chain-of-their-own", "- 1. A\n- 2. B\n\n- - 3. C",
          "- #A\n- #B\n\n- - 3.#C"),
    _case("a-bullet-is-no-ordered-marker", "- A\n- B", "- A\n- B"),
    _case("an-ordered-marker-in-a-bullet", "- 1. A", "- #A"),
    _case("two-markers-on-one-line", "1. 2. x", "#2.#x"),
    _case("a-marker-whose-text-is-a-marker-above-one", "3. 5. x", "3.#5.#x"),
    _case("a-heading-line-between-items", "1. A\n\n## Title\n\n2. B", "#A\n\n## Title\n\n#B"),
    # What the parser reads as text is no marker.
    _case("a-line-joins-the-paragraph-before-it", "The total is\n3. Million",
          "The total is\n3. Million"),
    _case("a-line-of-text-under-an-item", "1. a\nexplanation\n2. b", "#a\nexplanation\n#b"),
    _case("a-bold-number-under-an-item-is-text", "1. a\n2. b\n**3.** Million",
          "#a\n#b\n**3.** Million"),
    _case("a-number-in-fenced-code", "```\n1. a\n2. b\n```", "```\n1. a\n2. b\n```"),
    _case("a-number-in-a-tilde-fence", "~~~\n1. a\n2. b\n~~~", "~~~\n1. a\n2. b\n~~~"),
    _case("a-number-in-indented-code", "Intro\n\n    1. a\n    2. b",
          "Intro\n\n    1. a\n    2. b"),
    _case("a-bracketed-number", "(1) A\n(2) B", "(1) A\n(2) B"),
    _case("a-full-width-digit", "\uff11. A", "\uff11. A"),
    _case("a-no-break-space-after-the-marker", "3.\u00a0Million", "3.\u00a0Million"),
    _case("a-no-number-in-front-of-the-dot", ". A", ". A"),
    _case("nesting-just-inside-the-parsers-limit", "- - - - - - - - - 1. a",
          "- - - - - - - - - #a"),
    _case("quotes-just-inside-the-parsers-limit", "> > > > > > > > > > > > > > > > > > > 1. a",
          "> > > > > > > > > > > > > > > > > > > #a"),
    _case("nesting-beyond-the-parsers-limit", "- - - - - - - - - - 1. a",
          "- - - - - - - - - - 1. a"),
    _case("quotes-beyond-the-parsers-limit", "> > > > > > > > > > > > > > > > > > > > 1. a",
          "> > > > > > > > > > > > > > > > > > > > 1. a"),
    # The number a title starts with is numbering on a chain of its own, when emphasis really opens
    # and closes around it.
    _case("a-bold-title-with-the-number-outside", "**1.** A", "**#** A"),
    _case("a-bold-title-with-the-number-inside", "**1. A**", "**#A**"),
    _case("an-emphasised-number", "*1.* A", "*#* A"),
    _case("an-underscore-title", "__1.__ A", "__#__ A"),
    _case("a-closing-bracket-title", "**1)** A", "**#** A"),
    _case("a-title-in-strong-and-emphasis", "***1. Title***", "***#Title***"),
    _case("a-number-in-strong-and-emphasis-before-the-text", "***1.*** Title", "***#*** Title"),
    _case("a-title-in-underscore-strong-and-emphasis", "___1. Title___", "___#Title___"),
    _case("a-title-in-strong-around-emphasis", "**_1. Title_**", "**_#Title_**"),
    _case("a-title-in-emphasis-around-strong", "_**1. Title**_", "_**#Title**_"),
    _case("a-strong-that-never-closes", "**1. Million", "**1. Million"),
    _case("an-emphasis-that-never-closes", "*1. Million", "*1. Million"),
    _case("a-strong-that-cannot-open", "__1. foo__bar", "__1. foo__bar"),
    # A run of stars that a closer in the middle cuts in two is read differently by the parsers.
    _case("a-strong-cut-in-two-by-a-closer-and-followed-by-a-letter", "**1. a* x**t",
          "**1. a* x**t"),
    _case("a-strong-cut-in-two-by-a-closer", "**1. x* y**", "**1. x* y**"),
    _case("a-title-with-no-blank-after-the-emphasis", "**1.**Title", "**1.**Title"),
    _case("a-no-break-space-in-a-title", "**1.\u00a0x**", "**1.\u00a0x**"),
    _case("a-space-written-as-an-entity-in-a-title", "**1.&#32;x**", "**1.&#32;x**"),
    # The parser trims a no-break space off the start of a paragraph, the panel does not, so the
    # number is no title there.
    _case("a-title-behind-a-no-break-space", "\u00a0   __1.__ x", "\u00a0   __1.__ x"),
    _case("titles-that-count-up", "**1.** A\n\n**2.** B\n\n**3.** C",
          "**#** A\n\n**#** B\n\n**#** C"),
    _case("a-title-that-skips-the-count", "**1.** A\n\n**4.** B", "**#** A\n\n**4.** B"),
    _case("a-lone-bold-number", "**7.** Million", "**7.** Million"),
    _case("a-reported-title-moves-no-chain", "**7.** A\n\n**8.** B", "**7.** A\n\n**8.** B"),
    _case("a-title-chain-is-apart-from-the-list-chain", "1. A\n2. B\n\nText\n\n**3.** C",
          "#A\n#B\n\nText\n\n**3.** C"),
    _case("a-list-chain-is-apart-from-the-title-chain", "**1.** A\n\n**2.** B\n\nText\n\n3. C",
          "**#** A\n\n**#** B\n\nText\n\n3.#C"),
    _case("a-bold-number-in-the-middle-of-a-paragraph", "Intro\n\nSee **1.** Title",
          "Intro\n\nSee **1.** Title"),
    _case("bold-lines-joined-to-the-first-one", "**1.** A\n**2.** B", "**#** A\n**2.** B"),
    _case("a-title-inside-an-item", "- **1. A**\n- **2. B**", "- **#A**\n- **#B**"),
    _case("a-title-in-a-quote", "> **1. A**\n\n> **2. B**", "> **#A**\n\n> **#B**"),
    _case("a-list-item-whose-text-is-a-title", "1. **2. A**", "#**2.#A**"),
    # A heading may start with the bare number, followed by text.
    _case("a-heading", "## 1. Intro", "## #Intro"),
    _case("headings-that-count-up", "## 1. Intro\ntext\n## 2. Data\ntext\n## 3. Method",
          "## #Intro\ntext\n## #Data\ntext\n## #Method"),
    _case("a-heading-that-opens-above-one", "## 5. Data", "## 5.#Data"),
    _case("a-heading-with-a-bold-number", "### **1.** Method\n\n### **2.** Again",
          "### **#** Method\n\n### **#** Again"),
    _case("a-heading-that-holds-only-a-number", "# 1.", "# 1."),
    _case("a-heading-with-a-no-break-space-after-the-number", "# 1.\u00a0", "# 1.\u00a0"),
    _case("a-space-written-as-an-entity-in-a-heading", "# 1.&#32;x", "# 1.&#32;x"),
    _case("a-setext-title-after-a-heading", "# 1. A\n\n**2. Intro**\n========",
          "# #A\n\n**#Intro**\n========"),
    _case("a-first-item-with-an-underline-under-it", "1. Intro\n========", "#Intro\n========"),
    # A reported number that an ordinal word follows keeps its blanks, so the ordinal rule still
    # reads it.
    _case("an-ordinal-after-a-numbering-marker", "1. kv\u011btna", "#kv\u011btna"),
    _case("an-ordinal-after-a-reported-opening", "5. kv\u011btna 2027", "5. kv\u011btna 2027"),
    _case("an-ordinal-word-in-a-later-item", "1. A\n2. 5. kv\u011btna 2027",
          "#A\n#5. kv\u011btna 2027"),
    _case("a-word-that-is-no-ordinal-after-a-reported-opening", "5. Million", "5.#Million"),
    _case("an-ordinal-after-a-reported-opening-in-a-bullet", "- 5. kv\u011btna 2027",
          "- 5. kv\u011btna 2027"),
    _case("an-ordinal-after-a-numbering-marker-inside-a-list",
          "1. A\n\n2. kv\u011btna\n\n3. Million", "#A\n\n#kv\u011btna\n\n#Million"),
    _case("an-ordinal-word-after-a-nested-marker", "2. 1. kroku", "2.##kroku"),
    # A later item is numbering only where its number is its place (the first number plus the item's
    # index), 1, or a repeat of the item before it; any other number is checked.
    _case("a-repeated-number-is-numbering", "1. A\n2. B\n2. C", "#A\n#B\n#C"),
    _case("a-later-item-that-equals-its-place-after-an-opening-above-one", "5. A\n6. B\n7. C",
          "5.#A\n#B\n#C"),
    _case("a-later-item-that-skips-ahead-after-an-opening-above-one", "5. A\n6. B\n9. C",
          "5.#A\n#B\n9.#C"),
    _case("an-off-place-number-after-a-later-item", "1. A\n2. B\n42. C\n43. D",
          "#A\n#B\n42.#C\n43.#D"),
    _case("a-repeat-of-an-off-place-number", "1. A\n2. B\n42. C\n42. D", "#A\n#B\n42.#C\n#D"),
    _case("a-later-item-written-with-one", "1. A\n2. B\n1. C\n1. D", "#A\n#B\n#C\n#D"),
    _case("a-later-item-written-with-zero", "1. A\n0. B", "#A\n0.#B"),
    _case("leading-zeros-on-a-later-item-that-equals-its-place", "1. A\n002. B", "#A\n#B"),
    _case("a-later-item-in-a-list-that-opens-at-data", "2027. A\n2028. B\n2030. C",
          "2027.#A\n#B\n2030.#C"),
    # A number the check reads that starts a dotted date keeps the blanks after it, so the date step
    # drops the date as it does in a sentence; the other numbers of the date open no items.
    _case("a-date-after-a-reported-opening", "9. 11. 1989 padla ze\u010f",
          "9. 11. 1989 padla ze\u010f"),
    _case("a-date-after-a-reported-opening-with-a-capital", "12. 3. 2027 Kickoff",
          "12. 3. 2027 Kickoff"),
    _case("a-date-after-a-heading-number", "## 12. 3. 2027 Kickoff", "## 12. 3. 2027 Kickoff"),
    _case("a-date-in-a-bold-title", "**12. 3. 2027** zahajeni", "**12. 3. 2027** zahajeni"),
    _case("a-date-after-a-numbering-marker-stays-whole", "1. 3. 2027 Plan", "1. 3. 2027 Plan"),
    _case("a-date-in-a-bullet", "- 12. 3. 2027 Plan", "- 12. 3. 2027 Plan"),
    # A title has text after its number: a bold number that stands alone, or runs into punctuation,
    # is text.
    _case("a-bold-number-with-no-title-text", "**1.**", "**1.**"),
    _case("an-emphasised-number-with-no-title-text", "*1.*", "*1.*"),
    _case("an-underscore-number-with-no-title-text", "__1.__", "__1.__"),
    _case("a-number-in-strong-and-emphasis-with-no-title-text", "***1.***", "***1.***"),
    _case("a-heading-with-a-bold-number-and-no-text", "## **1.**", "## **1.**"),
    _case("a-bold-number-then-a-dash-and-a-digit", "**1.**-5", "**1.**-5"),
    _case("a-bold-number-then-a-comma-and-a-digit", "**1.**,5", "**1.**,5"),
    _case("a-bold-number-then-a-colon", "**1.**:", "**1.**:"),
    _case("a-bold-number-then-blanks-and-nothing", "**1.**   ", "**1.**   "),
    _case("a-bold-number-then-emphasis-with-no-text", "**1.** **", "**1.** **"),
    _case("a-bold-number-then-a-no-break-space-and-nothing", "**1.** \u00a0", "**1.** \u00a0"),
    _case("a-heading-number-then-a-no-break-space-and-nothing", "# 0. \u00a0", "# 0. \u00a0"),
    _case("a-heading-whose-only-text-is-a-closing-sequence", "# 1. # ", "# 1. # "),
    _case("a-bracket-heading-whose-only-text-is-a-closing-sequence", "## 1) ## ", "## 1) ## "),
    _case("a-bold-number-then-text-after-a-gap", "**1.**   Title", "**#**   Title"),
    _case("an-emphasis-opened-inside-the-title-text", "**1.*foo***", "**1.*foo***"),
    _case("a-number-in-code-inside-a-bold-title", "**`1.` A**", "**`1.` A**"),
    _case("a-decimal-in-a-bold-title", "**1.5** Million", "**1.5** Million"),
    _case("a-decimal-in-a-heading", "## 1.5 Data", "## 1.5 Data"),
    _case("a-bold-title-of-seven", "**7. A**", "**7.#A**"),
    _case("a-run-of-four-stars", "****1. x** y**", "****#x** y**"),
    # A title is a heading, or a paragraph whose number sits in emphasis, and its emphasis is read
    # with the reference definitions of the document.
    _case("an-unemphasised-paragraph-beyond-the-nesting-limit-sets-no-title",
          "- - - - - - - - - - 1. a\n\n## 2. Million", "- - - - - - - - - - 1. a\n\n## 2. Million"),
    _case("an-unemphasised-quote-paragraph-beyond-the-nesting-limit-sets-no-title",
          "> > > > > > > > > > > > > > > > > > > > 1. a\n\n## 2. Million",
          "> > > > > > > > > > > > > > > > > > > > 1. a\n\n## 2.#Million"),
    _case("a-title-whose-emphasis-a-reference-link-breaks",
          "**1. [foo**][ref]\n\n[ref]: https://example.com",
          "**1. [foo**][ref]\n\n[ref]: https://example.com"),
    _case("a-title-whose-reference-link-closes-inside-it",
          "**1. [foo][ref]**\n\n[ref]: https://example.com",
          "**#[foo][ref]**\n\n[ref]: https://example.com"),
    _case("a-title-whose-emphasis-a-reference-link-defined-above-breaks",
          "[a]: https://example.com\n\n**1. [a**][a]",
          "[a]: https://example.com\n\n**1. [a**][a]"),
    _case("a-title-whose-emphasis-a-reference-link-defined-below-breaks",
          "**1. [a**][a]\n\n[a]: https://example.com",
          "**1. [a**][a]\n\n[a]: https://example.com"),
    _case("a-title-whose-text-is-a-reference-link",
          "[a]: https://example.com\n\n**1.** [a] text",
          "[a]: https://example.com\n\n**#** [a] text"),
    _case("a-heading-ordinal-that-does-not-count", "## 5. kv\u011btna 2027",
          "## 5. kv\u011btna 2027"),
    _case("a-bold-title-ordinal-that-does-not-count", "**5. kv\u011btna 2027**",
          "**5. kv\u011btna 2027**"),
    _case("a-setext-heading-is-no-atx-heading", "**1.** A\n\nIntro\n=====\n\n**2.** B",
          "**#** A\n\nIntro\n=====\n\n**#** B"),
    _case("a-tab-after-the-heading-mark", "#\t1. Intro", "#\t#Intro"),
    _case("a-title-in-a-quote-after-a-top-level-title", "**1.** A\n\n> **2.** B",
          "**#** A\n\n> **#** B"),
    # Line endings, bullets, nesting and chains.
    _case("bare-carriage-returns", "1. A\r2. B\r\r3. C", "#A\r#B\r\r#C"),
    _case("a-plus-bullet", "+ A\n+ B", "+ A\n+ B"),
    _case("a-star-bullet-with-an-ordered-list-in-it", "* 1. A\n* 2. B", "* #A\n* #B"),
    _case("a-list-that-does-not-count-moves-no-chain", "3. A\n4. B\n\nText.\n\n5. C",
          "3.#A\n#B\n\nText.\n\n5.#C"),
    _case("two-lists-that-do-not-count-move-no-chain",
          "1. A\n2. B\n\nText.\n\n7. C\n\nText.\n\n3. D", "#A\n#B\n\nText.\n\n7.#C\n\nText.\n\n#D"),
    _case("a-bullet-list-between-ordered-items", "1. A\n- B\n2. C", "#A\n- B\n#C"),
    _case("a-delimiter-switch-with-a-gap", "1. A\n5) B", "#A\n5)#B"),
    _case("a-chain-restarts-at-one", "1. A\n2. B\n3. C\n\n1. X\n\n4. D",
          "#A\n#B\n#C\n\n#X\n\n4.#D"),
    _case("a-line-joins-a-paragraph-that-ends-in-the-total", "The total is\n1. First",
          "The total is\n#First"),
    _case("an-empty-item-after-a-paragraph-is-text", "The total is\n1.", "The total is\n1."),
    _case("an-escaped-dot-is-no-marker", "1\\. A", "1\\. A"),
    _case("a-tab-before-the-marker-is-code", "\t1. A", "\t1. A"),
    _case("many-blanks-after-the-marker-are-code", "1.     A", "#A"),
    _case("a-quote-with-no-blank-before-the-marker", ">1. A", ">#A"),
    _case("a-heading-in-an-item", "1. ## 1. A", "### #A"),
    _case("a-quote-in-an-item", "1. > 2. A", "#> 2.#A"),
    # Emphasis that closes right after the number counts only its own marks; a mark left over, or no
    # blank after it, leaves the number as text.
    _case("a-bold-number-with-a-leftover-star", "**1.*** Title", "**1.*** Title"),
    _case("a-bold-number-with-a-leftover-underscore", "**1.**__ Title", "**1.**__ Title"),
    _case("an-emphasised-number-with-a-leftover-star", "*1.** Title", "*1.** Title"),
    _case("a-bold-number-then-an-underscore-and-a-blank", "**1.**_ Title", "**1.**_ Title"),
    _case("a-tab-after-a-bold-number", "**1.**\tA", "**#**\tA"),
    _case("a-tab-inside-a-bold-title", "**1.\tA**", "**#A**"),
    _case("a-line-break-inside-a-bold-title", "**1.\nTitle**", "**1.\nTitle**"),
    _case("a-line-break-after-a-bold-number", "**1.**\nTitle", "**1.**\nTitle"),
    # The text of a heading ends before its closing sequence.
    _case("a-heading-with-a-closing-sequence-and-a-bold-number", "## **1.** ##", "## **1.** ##"),
    _case("a-second-heading-with-a-closing-sequence-and-a-bold-number", "# 1. A\n\n## **2.** ##",
          "# #A\n\n## **2.** ##"),
    # A dotted date that starts at a marker, numbering or not, stays whole for the date step.
    _case("a-date-right-after-a-numbering-marker", "1. 2. 2027 Kickoff", "1. 2. 2027 Kickoff"),
    _case("a-date-right-after-a-numbering-marker-in-a-bullet", "- 1. 5. 2027 Kickoff",
          "- 1. 5. 2027 Kickoff"),
    _case("two-dates-after-a-numbering-marker", "Project dates:\n\n1. 5. 2027 - 30. 6. 2027",
          "Project dates:\n\n1. 5. 2027 - 30. 6. 2027"),
    _case("a-date-of-ones-after-a-numbering-marker", "1. 1. 2027", "1. 1. 2027"),
    _case("a-date-then-a-later-item", "1. 5. 2027 A\n2. B", "1. 5. 2027 A\n#B"),
    _case("a-date-opening-a-list-with-a-later-item", "9. 11. 1989\n10. Next", "9. 11. 1989\n#Next"),
    _case("a-date-after-a-numbering-list", "1. A\n2. B\n\nText.\n\n3. 11. 1989",
          "#A\n#B\n\nText.\n\n3. 11. 1989"),
    _case("a-date-of-ones-and-nines", "9. 1. 1989", "9. 1. 1989"),
    _case("a-date-in-a-later-item", "1. A\n2. 9. 11. 1989", "#A\n#9. 11. 1989"),
    # A number kept whole for a date moves no chain, and is left to the check like any other.
    _case("headings-of-dates-move-no-title-chain",
          "## 1. 2. 2027\n\n## 2. 3. 2027\n\n## 3. Million",
          "## 1. 2. 2027\n\n## 2. 3. 2027\n\n## 3.#Million"),
    _case("a-heading-of-a-date-and-a-title-after-it", "## 1. 3. 2027 Kickoff\n\n## 2. Summary",
          "## 1. 3. 2027 Kickoff\n\n## 2.#Summary"),
    _case("a-list-opening-with-a-date-and-a-later-item", "1. 5. 2027\n2. B", "1. 5. 2027\n#B"),
    _case("a-list-opening-with-a-date-moves-no-chain-for-a-later-item",
          "1. 5. 2027\n2. B\n\nText\n\n3. C", "1. 5. 2027\n#B\n\nText\n\n3.#C"),
    _case("a-list-of-a-date-moves-no-list-chain", "1. 5. 2027\n\nText\n\n2. B",
          "1. 5. 2027\n\nText\n\n2.#B"),
    _case("a-bold-date-moves-no-title-chain", "**1. 2. 2027**\n\n**2.** B",
          "**1. 2. 2027**\n\n**2.** B"),
    _case("a-later-item-of-a-date-leaves-the-count-of-the-list", "1. A\n2. 5. 2027\n\nText\n\n3. C",
          "#A\n2. 5. 2027\n\nText\n\n#C"),
    _case("a-list-of-a-date-in-a-bullet-moves-no-chain", "- 1. 5. 2027\n\nText\n\n- 2. B",
          "- 1. 5. 2027\n\nText\n\n- 2.#B"),
    _case("a-list-of-a-date-in-an-item-moves-no-chain", "1. 1. 5. 2027\n\n   Text\n\n   2. B",
          "#1. 5. 2027\n\n   Text\n\n   2.#B"),
    # Chains: a quote closes, an off-place item moves no chain, a restart at one counts, and so
    # does a title repeat.
    _case("a-list-after-a-quote-has-a-chain-of-its-own", "> 1. A\n> 2. B\n\n3. C",
          "> #A\n> #B\n\n3.#C"),
    _case("a-repeated-title-number-counts", "**1.** A\n\n**2.** B\n\n**2.** C",
          "**#** A\n\n**#** B\n\n**#** C"),
    _case("a-later-item-that-is-off-its-place-keeps-the-blanks-before-an-ordinal",
          "1. A\n2. B\n9. kroku", "#A\n#B\n9. kroku"),
    _case("a-title-chain-restarts-at-one", "**1.** A\n\n**2.** B\n\n**1.** X\n\n**3.** C",
          "**#** A\n\n**#** B\n\n**#** X\n\n**3.** C"),
    _case("a-title-that-does-not-count-between-counting-ones", "**1.** A\n\n**7.** B\n\n**2.** C",
          "**#** A\n\n**7.** B\n\n**#** C"),
    _case("two-headings-of-one", "## 1. A\n\n## 1. B", "## #A\n\n## #B"),
    _case("an-off-place-later-item-moves-no-chain-and-the-next-list-is-one-more",
          "1. A\n42. B\n\nText.\n\n3. C", "#A\n42.#B\n\nText.\n\n#C"),
    _case("an-off-place-later-item-moves-no-chain-and-the-next-list-skips",
          "1. A\n42. B\n\nText.\n\n43. C", "#A\n42.#B\n\nText.\n\n43.#C"),
    _case("a-chain-restarts-at-one-and-the-next-list-skips",
          "1. A\n2. B\n\nText.\n\n1. X\n\nText.\n\n3. C", "#A\n#B\n\nText.\n\n#X\n\nText.\n\n3.#C"),
    _case("a-bullet-list-between-two-ordered-lists", "1. A\n2. B\n\n- X\n\n3. C",
          "#A\n#B\n\n- X\n\n#C"),
    # Titles in more shapes.
    _case("an-html-block-holding-a-marker", "<div>\n1. a\n</div>", "<div>\n1. a\n</div>"),
    _case("an-html-comment-holding-a-marker", "<!--\n1. a\n-->", "<!--\n1. a\n-->"),
    _case("a-heading-with-an-ordinal-and-a-month-name", "## 1. kv\u011btna", "## #kv\u011btna"),
    _case("a-bold-title-in-a-bullet-then-a-bold-title", "- **1. A**\n\n**2. B**",
          "- **#A**\n\n**#B**"),
    _case("a-bold-title-in-an-item", "1. **1. A**", "#**#A**"),
    _case("an-item-whose-text-is-an-item-of-one", "1. 1. x", "##x"),
    _case("an-underscore-title-that-cannot-close", "__1. x_ y__", "__1. x_ y__"),
    _case("a-single-underscore-title", "_1. A_", "_#A_"),
    _case("an-underscore-number-then-text", "_1._ A", "_#_ A"),
    _case("a-strong-opened-by-three-stars-and-closed-by-two", "***1. Title**", "***1. Title**"),
    _case("a-strong-in-a-split-run-of-three", "***1. x* y**", "***#x* y**"),
    _case("a-split-run-of-four", "****1. x* y***", "****#x* y***"),
    # Emphasis that spans a line break pairs its marks differently in the two parsers.
    _case("an-emphasis-that-closes-after-a-line-break", "*1. n\n**a* x**t*", "*1. n\n**a* x**t*"),
    _case("an-emphasis-that-closes-before-a-line-break", "**1. Intro**\nText", "**#Intro**\nText"),
    _case("an-emphasis-that-closes-after-a-hard-break", "**1. Intro  \nmore**",
          "**1. Intro  \nmore**"),
    _case("an-emphasis-that-closes-after-a-backslash-break", "**1. Intro\\\nmore**",
          "**1. Intro\\\nmore**"),
    # Only the emphasis that opens before the number counts, and it has to close before a break.
    _case("a-link-in-the-emphasis-does-not-close-it", "*1. n [a](b)\n**a* x**t*",
          "*1. n [a](b)\n**a* x**t*"),
    _case("an-inner-emphasis-does-not-close-the-title", "**1. *a*\nmore**", "**1. *a*\nmore**"),
    _case("a-reference-link-does-not-close-the-title", "**1. [a][ref]\nmore**\n\n[ref]: https://x",
          "**1. [a][ref]\nmore**\n\n[ref]: https://x"),
    _case("a-split-run-with-a-second-line", "***1. Title**\n**a* x**t*",
          "***1. Title**\n**a* x**t*"),
    _case("a-title-whose-emphasis-closes-after-an-inner-one", "**1. *a* b**\nmore",
          "**#*a* b**\nmore"),
    _case("a-hard-break-after-a-bold-number", "**1.**  \nTitle", "**1.**  \nTitle"),
    _case("a-backslash-break-after-a-bold-number", "**1.**\\\nTitle", "**1.**\\\nTitle"),
    _case("a-backslash-break-after-a-bold-number-and-a-space", "**1.** \\\nTitle",
          "**1.** \\\nTitle"),
    _case("a-backslash-break-after-a-bold-number-and-a-tab", "**1.**\t\\\nTitle",
          "**1.**\t\\\nTitle"),
    _case("a-backslash-and-a-space-after-a-bold-number-is-over-checked", "**1.** \\ \nTitle",
          "**1.** \\ \nTitle"),
    _case("a-backslash-break-after-title-text", "**1.** x\\\nTitle", "**#** x\\\nTitle"),
    _case("a-closing-bracket-heading", "## 1) Intro", "## #Intro"),
    _case("a-heading-with-bold-text-after-the-number", "## 1. **Intro**", "## #**Intro**"),
    _case("a-heading-with-an-unclosed-bold", "## 1. **", "## 1. **"),
    _case("a-bold-zero", "**0.** A", "**0.** A"),
    _case("a-heading-with-zero", "## 0. A", "## 0.#A"),
    _case("a-ten-digit-bold-number", "**1234567890. A**", "**1234567890. A**"),
    _case("a-setext-heading-with-a-bold-title", "**1. Intro**\n---", "**#Intro**\n---"),
    _case("an-indented-item", "  1. A", "  #A"),
    _case("an-indented-heading", "  ## 1. A", "  ## #A"),
    _case("an-empty-heading", "#", "#"),
    _case("an-empty-heading-with-a-blank", "## ", "## "),
]
_PARITY = [
    # Where markdown-it opens a list that the panel's parser reads as text, the number is left as
    # it stands. An item that cannot interrupt a paragraph (a number that is not 1, an empty item)
    # cannot, whatever its depth on the line, and cannot where the nearest line above is indented
    # code at its own level or a definition.
    _case("an-empty-item-nested-in-a-line-that-interrupts-a-paragraph", "u\n- 1.", "u\n- 1."),
    _case("a-nested-number-in-a-line-that-interrupts-a-paragraph",
          "- a\n\n  1. x\n  2. y\n\ntext\n- 3. z", "- a\n\n  #x\n  #y\n\ntext\n- 3. z"),
    _case("a-nested-number-in-a-bullet-that-interrupts-a-paragraph", "u\n- 1. a\n- 2. b",
          "u\n- #a\n- #b"),
    _case("an-item-nested-in-a-line-that-looks-empty", ".\n1. 2.", ".\n#2."),
    _case("a-number-after-a-definition", "1. a\n\n[a]: b\n2. x", "#a\n\n[a]: b\n2. x"),
    # A definition may run over several lines, and an item that cannot interrupt a paragraph
    # cannot interrupt it either.
    _case("an-empty-item-after-a-definition-over-two-lines", "[a]:\nb\n1.", "[a]:\nb\n1."),
    _case("an-empty-item-after-a-definition-with-a-title", "[a]: <b>\n\"title\nmore\"\n1.",
          "[a]: <b>\n\"title\nmore\"\n1."),
    _case("an-empty-item-after-a-definition-in-an-item", "- [a]:\n  b\n  1.", "- [a]:\n  b\n  1."),
    _case("an-empty-item-after-a-definition-in-a-quote", ">[a]:\n>b\n>1.", ">[a]:\n>b\n>1."),
    _case("a-number-after-a-definition-over-two-lines", "1. x\n\n[a]:\nb\n2. y",
          "#x\n\n[a]:\nb\n2. y"),
    _case("a-definition-after-an-empty-item-is-a-definition", "-\n[a]: b\n1.", "-\n[a]: b\n1."),
    _case("a-definition-over-two-lines-at-the-top-with-text-after-the-item", "[a]:\nb\n1.\nz",
          "[a]:\nb\n1.\nz"),
    _case("a-definition-under-a-heading", "# h\n[a]:\nb\n1.", "# h\n[a]:\nb\n1."),
    _case("a-number-after-indented-code", "1. a\n\n---\n\n    code\n2. x",
          "#a\n\n---\n\n    code\n2. x"),
    _case("a-number-after-indented-code-and-a-blank-line", "1. a\n\n---\n\n    code\n\n2. x",
          "#a\n\n---\n\n    code\n\n2. x"),
    # The text of a refused item is a paragraph, which the lines under it join up to the next blank
    # line.
    _case("a-refused-item-runs-on-over-the-lines-under-it", "u\n- 2. x\n**3.** y\n3. z",
          "u\n- 2. x\n**3.** y\n3. z"),
    _case("a-refused-item-and-a-title-under-it", "**1.** a\n\nu\n- 1.\n**2.** b",
          "**#** a\n\nu\n- 1.\n**2.** b"),
    _case("a-title-after-the-text-of-a-refused-item", "**1.** a\n\nu\n- 2. x\n\n**2.** b",
          "**#** a\n\nu\n- 2. x\n\n**#** b"),
    _case("a-title-under-a-paragraph-held-in-a-quote", "**1.** a\n\n> u\n    x\n**2.** b",
          "**#** a\n\n> u\n    x\n**2.** b"),
    _case("a-title-under-code-that-follows-a-definition", "**1.** a\n\n[a]: b\n    code\n**2.** t",
          "**#** a\n\n[a]: b\n    code\n**2.** t"),
    _case("an-item-in-the-lines-of-a-refused-list", "    e\n0. #\n\n\t1.", "    e\n0. #\n\n\t1."),
    # From a line that may start an HTML block to the end, nothing is numbering: the parsers
    # disagree on where such a block ends and what it swallows.
    _case("an-html-line-before-a-list", "<div>\n\n1. a\n2. b", "<div>\n\n1. a\n2. b"),
    _case("an-html-line-behind-a-closing-bracket-marker", "1) <b", "1) <b"),
    _case("an-html-line-behind-a-dotted-marker", "2. <b", "2. <b"),
    # A line of a no-break space is blank for one parser and text for the other.
    _case("a-joined-line-after-a-list-of-two-markers-sets-no-count", "e\n1. 1.\n.\n\n2)",
          "e\n#1.\n.\n\n2)"),
    _case("a-joined-line-under-the-last-item-sets-no-count", "1.\n5. [a]:b\n.\n1.\n\n2)",
          "#\n5.#[a]:b\n.\n1.\n\n2)"),
    _case("a-line-of-a-no-break-space", "1.\n5. [a]:b\n\u00a0\n1.\n\n2)",
          "#\n5.#[a]:b\n\u00a0\n1.\n\n2)"),
    _case("a-line-of-a-no-break-space-in-a-quote", "> 1. a\n>\u00a0\n> 2. b",
          "> #a\n>\u00a0\n> 2. b"),
    _case("an-html-comment-line-before-a-list", "<!-- x -->\n\n1. a\n2. b",
          "<!-- x -->\n\n1. a\n2. b"),
    _case("a-closing-tag-line-in-a-quote-before-a-list", "> </p>\n\n1. a\n2. b",
          "> </p>\n\n1. a\n2. b"),
    _case("an-html-line-under-an-item-before-a-title", "- a\n  <?x?>\n\n**1.** t",
          "- a\n  <?x?>\n\n**1.** t"),
    _case("a-tag-line-under-an-item-paragraph", "* a\n<b>\n\t1. x", "* a\n<b>\n\t1. x"),
    _case("a-heading-line-inside-an-html-block", "**1.** a\n\n3. b\n<b>\n# **2.**",
          "**#** a\n\n3.#b\n<b>\n# **2.**"),
    # More shapes of a refused item, a definition and an empty item.
    _case("an-empty-item-then-a-definition-then-an-empty-item", "3.\n[a]:b\n1.", "3.\n[a]:b\n1."),
    _case("an-empty-bullet-nested-in-a-bullet-that-interrupts", "u\n- -\n0. ", "u\n- -\n0. "),
    _case("an-empty-bullet-in-a-quote-that-interrupts", "u\n>-\n3. x", "u\n>-\n3. x"),
    _case("an-empty-item-in-a-quote-that-interrupts", "u\n>1.\n3. x", "u\n>1.\n3. x"),
    _case("a-code-line-under-a-definition-takes-the-lines-after-it",
          "1. a\n\n[a]: b\n    code\n2. x", "#a\n\n[a]: b\n    code\n2. x"),
    # Where the two parsers measure a prefix differently, the line is text.
    _case("an-indentation-that-mixes-tabs-and-spaces", "1. a\n\n \t1. b", "#a\n\n \t1. b"),
    _case("a-quote-marker-after-four-spaces", "1. a\n\n>\n    > 1. b", "#a\n\n>\n    > 1. b"),
    _case("a-quote-marker-after-a-tab", "9.\n\t>0. ", "9.\n\t>0. "),
    _case("a-tab-after-a-nested-marker", "> 1. \t2. x", "> #2. x"),
    _case("a-tab-after-a-marker-in-a-quote-makes-the-rest-code", "> > 99. \t**1.** x",
          "> > 99.#**1.** x"),
    _case("an-empty-item-and-a-list-after-blank-lines", "0.\n\n\n1.\n\ntext\n\n2) x",
          "0.\n\n\n#\n\ntext\n\n2)#x"),
    # A list that turns to text is cut over its whole span, whatever state its first line was in,
    # and a fence in it runs to the end of the answer.
    _case("a-refused-list-after-an-indented-line-with-a-star", "\t *\n2. a\n\n    1.",
          "\t *\n2. a\n\n    1."),
    _case("a-refused-list-after-an-indented-line-with-a-bracket", "\t t\n2) T\n\n\t*1.*",
          "\t t\n2) T\n\n\t*1.*"),
    _case("a-refused-list-after-an-indented-line-with-a-dot", "\t u\n0. .\n\n    1.",
          "\t u\n0. .\n\n    1."),
    _case("a-refused-list-after-a-definition-and-a-year",
          "[a]: b\n5. a\n2) b\n\n    1.\n    2027. Million",
          "[a]: b\n5. a\n2) b\n\n    1.\n    2027. Million"),
    _case("a-refused-list-after-code-and-a-year", "    d\n0)\n2. b\n\n    1.\n    2027. Million",
          "    d\n0)\n2. b\n\n    1.\n    2027. Million"),
    _case("a-refused-list-after-a-definition-and-an-empty-item-and-a-year",
          "[a]: b\n0)\n2. b\n\n    1.\n    2027. Million",
          "[a]: b\n0)\n2. b\n\n    1.\n    2027. Million"),
    _case("a-refused-list-after-an-indented-line-and-a-year", "\t a\n0. a\n\n\t1.\n\t2027. Million",
          "\t a\n0. a\n\n\t1.\n\t2027. Million"),
    _case("a-fence-in-a-refused-list-runs-to-the-end-of-the-answer", "    t\n5. o\n\n   ```\n\n>1.",
          "    t\n5. o\n\n   ```\n\n>1."),
    _case("a-later-item-on-a-cut-line-counts-for-the-list", ":\n1. 1.\n2.\n1.\n>\n2.",
          ":\n#1.\n2.\n1.\n>\n2."),
    _case("a-later-item-on-a-cut-line-counts-in-the-list-before-the-next",
          "1.\n\t \t\n1. a\n\n2. b", "#\n\t \t\n1. a\n\n2.#b"),
    _case("a-definition-and-an-empty-item-after-a-blank-line", "- [a]:b\n[0]:u\n\n  2.\n0.",
          "- [a]:b\n[0]:u\n\n  2.\n0."),
    # A tab after four quote marks is code for micromark and an item for markdown-it. After three
    # spaced marks micromark reads an item nested in the quotes, and the reader leaves its numbers
    # checked all the same (over-checking is the safe direction). After one or two marks both read
    # it the same.
    _case("a-tab-after-four-quote-marks", ">>>>\t 1. a\n>>>>\t 2027. Million",
          ">>>>\t 1. a\n>>>>\t 2027. Million"),
    _case("a-tab-after-one-quote-mark", ">\t 1. a\n>\t 2027. Million", ">\t #a\n>\t 2027.#Million"),
    _case("a-tab-after-two-spaced-quote-marks", "> >\t 1. a\n> >\t 2027. Million",
          "> >\t #a\n> >\t 2027.#Million"),
    _case("a-tab-after-two-quote-marks", ">>\t 1. a\n>>\t 2027. Million",
          ">>\t #a\n>>\t 2027.#Million"),
    _case("a-tab-after-three-spaced-quote-marks", "> > > \t1. a\n> > > \t2027. Million",
          "> > > \t1. a\n> > > \t2027. Million"),
    _case("a-tab-between-quote-marks-after-a-tab", "> \t> > \t7. a\n> \t> > \t8. b",
          "> \t> > \t7. a\n> \t> > \t8. b"),
    _case("a-tab-between-three-quote-marks", "> \t>\t> 7. a\n> \t>\t> 8. b",
          "> \t>\t> 7. a\n> \t>\t> 8. b"),
    # Both parsers read a nested quote and list in the first row; the reader still over-checks it,
    # the safe direction, because its prefix rule cannot tell it from the shapes they measure
    # differently.
    _case("a-tab-between-quote-marks-behind-a-bullet", "- >>\t>\t1. a\n- >>\t>\t2. b",
          "- >>\t>\t1. a\n- >>\t>\t2. b"),
    # In the second row micromark reads code inside three quotes and markdown-it nested lists, so
    # the reader's reading is exact parity.
    _case("a-tab-between-spaced-quote-marks-behind-a-marker",
          "2) > \t> > \t1. a\n2) > \t> > \t2. b", "2) > \t> > \t1. a\n2) > \t> > \t2. b"),
    _case("a-space-and-a-tab-between-quote-marks", ">>>1. a\n> > \t>2. b", ">>>#a\n> > \t>2. b"),
    _case("a-tab-after-quote-marks-behind-a-space", " >>>\t 1. a\n >>>\t 2027. Million",
          " >>>\t 1. a\n >>>\t 2027. Million"),
    _case("a-tab-after-quote-marks-behind-a-bullet", "- >>>\t  1. a\n- >>>\t  2027. Million",
          "- >>>\t  1. a\n- >>>\t  2027. Million"),
    _case("a-tab-after-quote-marks-behind-a-marker", "1.  >>>>\t 1. a\n>>>>\t 2027. Million",
          "1.  >>>>\t 1. a\n>>>>\t 2027. Million"),
    _case("a-tab-after-spaced-quote-marks-behind-indentation",
          "   > > >\t 1. a\n   > > >\t 2027. Million",
          "   > > >\t 1. a\n   > > >\t 2027. Million"),
    _case("a-list-opening-above-one-behind-a-tab-after-quote-marks",
          " >>>\t 2024. a\n >>>\t 2025. b", " >>>\t 2024. a\n >>>\t 2025. b"),
    _case("a-tab-after-two-quote-marks-behind-a-space", " >>\t 1. a\n >>\t 2027. Million",
          " >>\t #a\n >>\t 2027.#Million"),
    _case("a-title-under-a-tab-after-spaced-quote-marks", ">> > \tx\n__1.__ b",
          ">> > \tx\n__1.__ b"),
    _case("a-title-under-a-tab-after-two-spaced-quote-marks", "> > \tx\n__1.__ b",
          "> > \tx\n__#__ b"),
    # A quote mark behind four columns of indentation, after other quote marks, is code for
    # micromark.
    _case("a-quote-mark-after-indentation-behind-a-quote", ">>\n>     >1)", ">>\n>     >1)"),
    _case("a-quote-mark-after-indentation-behind-a-quote-and-an-item", ">> - 1) a\n>     >   2. b",
          ">> - #a\n>     >   2. b"),
    _case("two-items-after-indentation-behind-a-quote", ">>\n>     >1. a\n>     >2. b",
          ">>\n>     >1. a\n>     >2. b"),
    _case("a-no-break-space-after-a-heading-number", "# 1.\u00a0", "# 1.\u00a0"),
    _case("a-heading-ends-the-text-of-a-refused-item", "u\n- 2. x\n# 1. Intro",
          "u\n- 2. x\n# #Intro"),
    _case("a-fence-under-a-refused-item-runs-to-the-end", "    `\n2.\n   ~~~\n- 1.",
          "    `\n2.\n   ~~~\n- 1."),
    _case("a-paragraph-under-a-closed-definition-reads-nothing-after", ">[a]:b\ne\n>\n2) ",
          ">[a]:b\ne\n>\n2) "),
    _case("a-later-item-of-a-list-whose-first-item-is-text", "u\n1. 0.\n3.\n\n9.",
          "u\n#0.\n3.\n\n9."),
    _case("a-later-item-after-a-refused-one-is-text", "1.\n[a]:b\n1.\n2.", "#\n[a]:b\n1.\n2."),
    _case("a-fence-ends-the-text-of-a-refused-item", "u\n- 2. x\n```\n**3.** y\n```",
          "u\n- 2. x\n```\n**3.** y\n```"),
    _case("a-fence-in-an-item-runs-to-the-end-of-the-answer", "u\n- 2. x\n  ```\n  y\n\n3. z",
          "u\n- 2. x\n  ```\n  y\n\n3. z"),
    _case("a-star-rule-ends-the-text-of-a-refused-item", "u\n- 2. x\n***\n3. z",
          "u\n- 2. x\n***\n3.#z"),
    _case("a-spaced-star-rule-ends-the-text-of-a-refused-item", "u\n- 2. x\n* * *\n3. z",
          "u\n- 2. x\n* * *\n3.#z"),
    _case("a-dash-rule-ends-the-text-of-a-refused-item", "u\n- 2. x\n---\n3. z",
          "u\n- 2. x\n---\n3.#z"),
    _case("an-underscore-rule-ends-the-text-of-a-refused-item", "u\n- 2. x\n___\n3. z",
          "u\n- 2. x\n___\n3.#z"),
    _case("a-heading-in-a-quote-ends-the-text-of-a-refused-item", "> u\n> - 2. x\n> # 1. z",
          "> u\n> - 2. x\n> # #z"),
    _case("a-fence-in-a-quote-behind-a-line-that-looks-blank", "\t \n>```\n2. ", "\t \n>```\n2. "),
    _case("a-list-after-the-text-of-a-refused-item", "u\n- 2. x\n\n3. z", "u\n- 2. x\n\n3.#z"),
    _case("a-title-after-the-last-item-of-a-refused-list", "    *\n0. -\n\n   e\n1.\n_1. T_",
          "    *\n0. -\n\n   e\n1.\n_1. T_"),
    _case("an-empty-item-line-is-no-definition", "1.\n2)\n1.\n5.\n9.\n\n2)",
          "#\n#\n#\n5.\n9.\n\n2)"),
    _case("a-definition-inside-an-item", "0. [a]:b\n1)", "0.#[a]:b\n#"),
    _case("an-indented-line-in-code-looks-blank", "\t>\n1.", "\t>\n1."),
    _case("an-indented-line-in-code-looks-blank-before-a-blank-line", "\t>\n\n1.", "\t>\n\n1."),
    _case("a-later-item-under-a-tag-line", "1. _\n<b>\n.\n2.", "#_\n<b>\n.\n2."),
    _case("a-refused-item-after-a-definition-joins-no-list", "1.\n[a]:b\n5.\n\n3.",
          "#\n[a]:b\n5.\n\n3."),
    _case("a-refused-item-above-one-after-a-definition-joins-no-list", "1.\n[a]:b\n5.\n\n7.",
          "#\n[a]:b\n5.\n\n7."),
    _case("a-refused-item-with-text-after-a-definition-joins-no-list", "1.\n[a]:b\n5. x\n\n3. y",
          "#\n[a]:b\n5. x\n\n3. y"),
    _case("an-empty-item-after-a-definition-joins-no-list", "1.\n[a]:b\n1.\n\n2. y",
          "#\n[a]:b\n1.\n\n2. y"),
    _case("a-list-after-definition-lines-goes-on-the-list-above", "5. [a]:b\n[a]:b\n1. u\n2)",
          "5.#[a]:b\n[a]:b\n#u\n2)"),
    # A definition and then a blank line between two lists ends the first; a definition alone does
    # not.
    _case("a-definition-and-a-blank-line-between-lists-join-nothing", "1.\n[a]:b\n\n1.\n*\n3.",
          "#\n[a]:b\n\n#\n*\n3."),
    _case("a-list-after-a-definition-and-a-blank-line-is-a-new-list", "3.\n[a]:b\n\n0.",
          "3.\n[a]:b\n\n0."),
    _case("a-quote-between-two-lists-ends-the-first", "9.\n>5.", "9.\n>5."),
    _case("a-bullet-between-two-lists-ends-the-first", "1.\n+ 0.", "#\n+ 0."),
    _case("a-bullet-between-two-ordered-lists-ends-the-first", "3.\n- 3.", "3.\n- 3."),
    _case("a-closing-bracket-list-after-an-ordered-list", "3.\n2) 3.", "3.\n2)#3."),
    _case("a-quote-after-two-items-ends-the-list", "1.\n1.\n>3.", "#\n#\n>3."),
    _case("a-bullet-after-an-item-ends-the-list", "1.\n- 1.\n3.", "#\n- #\n3."),
    _case("a-code-line-under-a-paragraph-held-in-a-quote", "**1.** a\n\n> > u\n\t---\n**2.** b",
          "**#** a\n\n> > u\n\t---\n**2.** b"),
    _case("a-setext-heading-under-a-definition-that-ends-an-item",
          "**1.** a\n\n- b\n  [a]: c\nu\n=\n**2.** t", "**#** a\n\n- b\n  [a]: c\nu\n=\n**2.** t"),
    _case("a-setext-heading-under-an-empty-item-with-a-definition", "-\n\t[a]: b\nu\n=\n**1.** t",
          "-\n\t[a]: b\nu\n=\n**1.** t"),
    _case("a-title-under-a-definition-that-ends-an-item", "- a\n  [a]: b\n**1.** x",
          "- a\n  [a]: b\n**1.** x"),
    _case("a-title-under-a-definition-that-ends-a-quote", "**1.** a\n\n>[a]:b\nu\n>**2.** t",
          "**#** a\n\n>[a]:b\nu\n>**2.** t"),
    _case("a-title-under-a-definition-over-two-lines-that-ends-a-quote",
          "**1.** a\n\n>[a]:\n>b\nu\n>**2.** t", "**#** a\n\n>[a]:\n>b\nu\n>**2.** t"),
    # ``>> * \t.`` is a paragraph that the line under it continues lazily, not code; the number is
    # left checked as a line the parsers measure differently.
    _case("a-title-under-a-paragraph-ending-in-a-tab-in-a-quote", "**1.** a\n\n>> * \t.\n**2.** t",
          "**#** a\n\n>> * \t.\n**2.** t"),
    # An item that opens at 1 interrupts nothing, so it is numbering after code.
    _case("a-list-after-code-that-opens-at-one", "1. a\n\n---\n\n    code\n1. x",
          "#a\n\n---\n\n    code\n#x"),
    # The HTML rule starts at the first line that may start HTML: a list before it is numbering, and
    # a less-than sign that no tag follows starts nothing.
    _case("a-list-before-an-html-line", "1. a\n2. b\n\n<div>", "#a\n#b\n\n<div>"),
    _case("a-less-than-sign-before-a-space-is-no-html", "1. a\n\n< x\n\n2. b", "#a\n\n< x\n\n#b"),
    # An autolink is a paragraph with a link for both parsers, so it guards nothing; a tag and an
    # address that does not close do.
    _case("an-autolink-line-before-a-list", "Sources:\n<https://a.example>\n\n1. a\n2. b\n3. c",
          "Sources:\n<https://a.example>\n\n#a\n#b\n#c"),
    _case("a-mailto-autolink-line-before-a-list", "<mailto:x@y.z>\n\n1. a\n2. b",
          "<mailto:x@y.z>\n\n#a\n#b"),
    _case("an-email-autolink-line-before-a-list", "<a@b.c>\n\n1. a\n2. b", "<a@b.c>\n\n#a\n#b"),
    _case("an-autolink-that-does-not-close-guards-the-list", "<https://a.example\n\n1. a\n2. b",
          "<https://a.example\n\n1. a\n2. b"),
    # An item whose text ends in a number, a bullet or a star is no empty item.
    _case("an-item-text-ending-in-a-number", "Intro:\n1. Read chapter 2.\n2. Done",
          "Intro:\n#Read chapter 2.\n#Done"),
    _case("an-item-text-ending-in-a-date-and-a-year",
          "Term\u00edny:\n1. Pod\u00e1n\u00ed do 31. 12. 2027.\n2. Schv\u00e1len\u00ed v roce 2028.\n3. Start",
          "Term\u00edny:\n#Pod\u00e1n\u00ed do 31. 12. 2027.\n#Schv\u00e1len\u00ed v roce 2028.\n#Start"),
    _case("an-item-text-ending-in-a-hyphen", "Intro:\n1. Read -\n2. Done\n3. x",
          "Intro:\n#Read -\n#Done\n#x"),
    _case("a-bullet-text-ending-in-a-number-with-a-list-under-it",
          "- Read chapter 2.\n  1. a\n  2. b\n- c", "- Read chapter 2.\n  #a\n  #b\n- c"),
    _case("an-empty-first-item-after-a-paragraph", "Intro:\n1.\n2. Done\n3. x",
          "Intro:\n1.\n2. Done\n3. x"),
    # Shapes that look like an item the panel refuses and are not: an item whose text is a
    # definition is not empty, a new item of a list above closes the item before it, and a nested
    # item after an empty one is no interruption.
    _case("an-item-whose-text-is-a-definition", "text\n1. [a]: b", "text\n#[a]: b"),
    _case("a-new-item-of-the-list-above", "1. .\n0. 1.", "#.\n0.##"),
    _case("a-new-item-under-a-nested-list", "- A\n  1. X\n- 1. B", "- A\n  #X\n- #B"),
    _case("a-quote-under-an-item-that-closes-a-nested-list", "- A\n  1. X\n- B\n> 1. Q",
          "- A\n  #X\n- B\n> #Q"),
    _case("an-empty-item-is-no-definition-that-a-nested-item-interrupts", "1.\n   1)", "#\n   #"),
    _case("a-title-line-with-a-definition-like-start", "*1. [1]: x*", "*#[1]: x*"),
    # The panel shows a ``[n]:`` line as text, so it is a line of the paragraph a number joins.
    # A numeric definition is text for the panel, so a bold number under it joins its paragraph;
    # a named one is hidden, and the number starts a paragraph.
    _case("a-reference-line-before-a-number", "1. a\n2. b\n\n[1]: u\n3. c",
          "#a\n#b\n\n[1]: u\n3. c"),
    _case("a-numeric-definition-is-text-the-bold-number-joins", "[1]: u\n**1.** x",
          "[1]: u\n**1.** x"),
    _case("a-numeric-definition-with-blanks-in-its-label", "[ 12 ]: u\n**1.** x",
          "[ 12 ]: u\n**1.** x"),
    _case("a-definition-with-a-zero-label-is-hidden", "[0]: u\n**1.** x", "[0]: u\n**#** x"),
    _case("a-definition-with-a-leading-zero-label-is-hidden", "[01]: u\n**1.** x",
          "[01]: u\n**#** x"),
    _case("a-numeric-definition-in-an-item", "- [1]: u\n  **1.** x", "- [1]: u\n  **1.** x"),
    _case("a-numeric-definition-in-a-quote", "> [1]: u\n> **1.** x", "> [1]: u\n> **1.** x"),
    _case("a-named-definition-is-hidden-and-the-number-starts-a-paragraph", "[a]: u\n**1.** x",
          "[a]: u\n**#** x"),
    # The panel hides a ``[n]:`` line from its parser except in top-level fenced code and on a line
    # with four spaces or a tab, where it is a definition for both parsers.
    _case("a-definition-at-four-spaces-in-an-item", "- a\n\n    [1]: u\n    3. z",
          "- a\n\n    [1]: u\n    3. z"),
    _case("a-definition-in-a-top-level-fence", "```\n[1]: u\n1. x\n```\n\n1. a\n2. b",
          "```\n[1]: u\n1. x\n```\n\n#a\n#b"),
    _case("a-definition-at-a-tab-and-an-item-under-a-definition", "2. b\n\n\t[1]: u\n[1]:\n1. a",
          "2.#b\n\n\t[1]: u\n[1]:\n1. a"),
    _case("a-definition-at-a-tab-under-a-bullet", "- a\n\n\t[1]: u\n[1]:\n1. a",
          "- a\n\n\t[1]: u\n[1]:\n1. a"),
    _case("a-definition-after-a-fence-opened-inside-an-item", "1. a\n   ```\n[1]: u\n**1.** x",
          "#a\n   ```\n[1]: u\n**#** x"),
    _case("a-definition-at-a-tab-and-a-definition-and-an-item", "- a\n\n\t[1]: u\n[1]: u\n2. b",
          "- a\n\n\t[1]: u\n[1]: u\n2. b"),
    _case("a-longer-fence-closes-a-fence", "```\n````\n[1]: u\n**1.** x",
          "```\n````\n[1]: u\n**1.** x"),
    _case("a-fence-of-another-mark-does-not-close-a-fence", "```\n~~~~\n```\n[1]: u\n**1.** x",
          "```\n~~~~\n```\n[1]: u\n**1.** x"),
    _case("a-closing-fence-with-a-trailing-blank", "``` \n``` \n[1]: u\n**1.** x\ntext",
          "``` \n``` \n[1]: u\n**1.** x\ntext"),
    _case("a-backtick-fence-with-a-backtick-in-its-info-is-no-fence",
          "```x`\n```\n  ```\n[1]: u\n**1.** x", "```x`\n```\n  ```\n[1]: u\n**1.** x"),
    _case("a-shorter-fence-does-not-close-a-longer-one",
          "1. a\n   ````\n   ```\n[1]: u\n**1.** x", "#a\n   ````\n   ```\n[1]: u\n**#** x"),
    _case("a-definition-at-two-spaces-and-a-title", "  [1]: u\n**1.** x", "  [1]: u\n**1.** x"),
    _case("a-definition-at-four-spaces-and-a-title", "    [1]: u\n**1.** x", "    [1]: u\n**#** x"),
    _case("a-definition-in-a-quote-and-a-title", ">[1]: u\n>**1.** x", ">[1]: u\n>**1.** x"),
    _case("a-definition-over-two-lines-and-a-title", "[1]:\nu\n**1.** x", "[1]:\nu\n**1.** x"),
    _case("a-definition-and-an-item", "[1]: u\n1. a", "[1]: u\n#a"),
    _case("a-text-definition-and-an-item", "[a]: b\n1. x", "[a]: b\n#x"),
    # Two lists with only definitions between them are one list for the panel when the first ends
    # in a paragraph, which a definition cannot interrupt, and two when it ends in a heading.
    _case("a-definition-between-two-items-of-a-quote", "> 1. a\n> [b]: u\n> 1. c\n\n> 3. e",
          "> #a\n> [b]: u\n> #c\n\n> #e"),
    _case("a-blank-line-before-a-definition-ends-the-list",
          "> 1. a\n>\n> [b]: u\n> 1. c\n\n> 3. e", "> #a\n>\n> [b]: u\n> #c\n\n> 3.#e"),
    _case("a-definition-under-a-heading-ends-the-list",
          "> 1. # a\n> [b]: u\n> 1. c\n\n> 3. e", "> ## a\n> [b]: u\n> #c\n\n> 3.#e"),
    # The numbers a later item can have: 1, a repeat, its place counted from the first number.
    _case("a-repeat-of-an-item-that-is-not-one", "1. x\n\nNote\n\n2. a\n2. b",
          "#x\n\nNote\n\n#a\n#b"),
    _case("a-place-apart-from-the-chain", "1. a\n5. b\n3. c", "#a\n5.#b\n#c"),
    _case("a-closed-fence-in-a-refused-list-and-items-after-it",
          "u\n2. a\n   ```\n   x\n   ```\n3. b\n4. c", "u\n2. a\n   ```\n   x\n   ```\n3.#b\n#c"),
    _case("a-quote-item-that-cannot-interrupt", "u\n> 2. a", "u\n> 2. a"),
    _case("two-quote-items-that-cannot-interrupt", "u\n> 2. a\n> 3. b", "u\n> 2. a\n> 3. b"),
    _case("an-item-text-ending-in-a-star", "Intro:\n1. Read *\n2. Done\n3. x",
          "Intro:\n#Read *\n#Done\n#x"),
    # The guard of an HTML line holds for a tag at four spaces, and lets an autolink in a quote or
    # in a line of text through.
    _case("an-indented-tag-line-before-a-list", "    <div>\n\n1. a", "    <div>\n\n1. a"),
    _case("an-autolink-in-a-quote-before-a-list", "> <https://a.example>\n\n1. a",
          "> <https://a.example>\n\n#a"),
    _case("an-autolink-and-text-before-a-list", "<https://a.example> text\n\n1. a",
          "<https://a.example> text\n\n#a"),
    # A later item on a line the panel shows as text, and a definition that ends a quote over an
    # indented line.
    _case("a-later-item-on-a-line-with-a-tab-and-a-space", "   1. a\n \t2. b\n\nPara\n\n   3. c",
          "   #a\n \t2. b\n\nPara\n\n   3.#c"),
    _case("an-indented-line-after-a-definition-in-a-quote",
          "> [a]: https://example.com\n    b\n\n1. c", "> [a]: https://example.com\n    b\n\n#c"),
    _case("a-line-after-a-definition-in-a-quote",
          "> [a]: https://example.com\nb\n\n1. c", "> [a]: https://example.com\nb\n\n1. c"),
]
# fmt: on


class TestWhichNumbersTheReaderBreaks:
    """The reader breaks the numbers the panel shows as list numbering, and no others."""

    @pytest.mark.parametrize(("answer", "expected"), _CORE)
    def test_the_numbering_of_lists_and_titles_is_read_as_the_panel_shows_it(
        self, answer, expected
    ):
        """
        GIVEN an answer with a list, a title or a number that is no marker
        WHEN the reader breaks what it reads as numbering
        THEN the marker and the blanks after it are broken where the panel shows list numbering,
             only the blanks where the number stays as written, and nothing where it is no marker
        """
        assert _broken(answer) == expected

    @pytest.mark.parametrize(("answer", "expected"), _PARITY)
    def test_a_shape_the_two_parsers_read_differently_is_read_as_text(self, answer, expected):
        """
        GIVEN an answer in a shape where markdown-it opens a list or starts a title that the
              panel's parser shows as text, or the other way round, or one the reader cannot tell
              from those and leaves checked
        WHEN the reader breaks what it reads as numbering
        THEN the number is left as it stands wherever the panel shows text, and a doubt never
             hides a number
        """
        assert _broken(answer) == expected

    @pytest.mark.parametrize(
        ("answer", "items"),
        [
            pytest.param("1. A", [(True, "7", ".")], id="another-number"),
            pytest.param("1. A", [(True, "1", ")")], id="another-closing-mark"),
            pytest.param("1. A", [(False, "", "-")], id="a-bullet-where-an-ordered-marker-stands"),
            pytest.param("- 1. A", [(False, "", "*"), (True, "1", ".")], id="another-bullet"),
        ],
    )
    def test_a_marker_the_parser_did_not_report_is_not_read_as_numbering(
        self, monkeypatch, answer, items
    ):
        """
        GIVEN a line whose markers are not the items the parser reports for it (another number,
              another closing mark, another bullet, a bullet where an ordered marker stands)
        WHEN the reader breaks what it reads as numbering
        THEN nothing on the line is broken: a doubt leaves the number to the check
        """
        reported = [
            list_numbering._ListItem(ordered, mark, digits, True) for ordered, digits, mark in items
        ]
        monkeypatch.setattr(
            list_numbering._ListReader, "read", lambda _reader: ({0: reported}, set())
        )

        assert list_numbering.break_ranges(answer, _ORDINAL, _DATE) == []

    def test_a_paragraph_that_starts_with_a_bare_number_is_no_title(self):
        """
        GIVEN a block that is no heading and whose number sits in no emphasis, which the parser
              would open as a list if it could
        WHEN the reader asks whether it is a title
        THEN it is not, and the same text as a heading is
        """
        children = list_numbering._MARKDOWN.parseInline("1. a")[0].children
        paragraph = list_numbering._TitleBlock("1. a", heading=False, children=children)
        heading = list_numbering._TitleBlock("1. a", heading=True, children=children)

        assert list_numbering._title_number(paragraph) is None
        assert list_numbering._title_number(heading) == (0, "1", 2)

    @pytest.mark.parametrize(
        "word",
        [
            *("million", "Millions", "billion", "thousand", "bn", "mn", "times", "percent", "pp"),
            *(
                "tis.",
                "tis\u00edce",
                "mil.",
                "mio",
                "mln",
                "milion\u016f",
                "mld.",
                "mrd",
                "miliardy",
            ),
            *("kr\u00e1t", "procenta", "CZK", "K\u010d", "EUR", "USD", "GBP", "__million__"),
        ],
    )
    def test_a_number_before_a_size_a_unit_or_a_currency_opens_no_section(self, word: str):
        """
        GIVEN a heading that starts with 1.1 and a word of quantity
        WHEN the reader says what to break
        THEN the number is no section number, as it is before any other word
        """
        assert _broken(f"## 1.1 {word} saved") == f"## 1.1 {word} saved"
        assert _broken("## 1.1 Milestones saved") == "## #Milestones saved"

    @pytest.mark.parametrize(
        "answer",
        [pytest.param(row.values[0], id=row.id) for row in (*_CORE, *_PARITY)],
    )
    def test_the_ranges_are_in_order_apart_and_not_empty(self, answer):
        """
        GIVEN any answer of the table
        WHEN the reader says what to break
        THEN the ranges are not empty, come in order and do not overlap
        """
        ranges = list_numbering.break_ranges(answer, _ORDINAL, _DATE)

        assert all(start < stop for start, stop in ranges)
        assert all(left[1] <= right[0] for left, right in pairwise(ranges))


# Pieces of an answer that start, join or break a title, a list or a definition.
# fmt: off
_PIECES = [
    "**1.** x", "_1._ y", "## 2. z", "[a]: b", "[a]", "[a**][a]", "***3. t***", "**1. [a**][a]",
    "*", "_", "**", "`", "1. ", "2. ", "- ", "> ", " ", "\t", "x", "\n", "\n\n", "===", "<b>",
]
# fmt: on


def _titles_from_a_full_parse(
    tokens: list[Token], cut: set[int], _env: EnvType
) -> dict[int, list_numbering._TitleBlock]:
    """Read every paragraph and heading with the inline tokens the full parse gave it."""
    blocks = {}
    for token, inline in pairwise(tokens):
        if (
            token.type in ("paragraph_open", "heading_open")
            and token.map
            and token.map[0] not in cut
        ):
            children = [c for c in inline.children or [] if c.type != "text" or c.content]
            blocks[token.map[0]] = list_numbering._TitleBlock(
                inline.content, token.type == "heading_open", children
            )
    return blocks


class TestTheInlineParseIsLimitedToTheBlocksThatCanBeTitles:
    """Parsing inline text only where a title may start changes no range the reader breaks."""

    @settings(max_examples=500, deadline=None, derandomize=True)
    @given(st.lists(st.sampled_from(_PIECES), max_size=14).map("".join))
    def test_the_ranges_equal_those_of_a_parse_of_every_block(self, answer):
        """
        GIVEN an answer drawn from title numbers, headings, definitions, brackets, emphasis marks,
              list and quote marks and blank lines
        WHEN the reader breaks what it reads as numbering, once as it is and once with the inline
             tokens of every paragraph and heading from the full parse
        THEN the two give the same ranges
        """
        found = list_numbering.break_ranges(answer, _ORDINAL, _DATE)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(list_numbering, "_BLOCKS", list_numbering._MARKDOWN)
            patch.setattr(list_numbering, "_titles", _titles_from_a_full_parse)

            assert found == list_numbering.break_ranges(answer, _ORDINAL, _DATE)


class TestTheReaderIsReadInLinearTime:
    """A long answer of one shape is read in time that grows with its length."""

    @pytest.mark.parametrize(
        ("build", "size"),
        [
            pytest.param(
                lambda n: "text\n" + "\n".join(f"- {i}. a" for i in range(2, n + 2)),
                6000,
                id="refused-items",
            ),
            pytest.param(lambda n: "1. a\n" * n, 20_000, id="the-first-number-on-every-line"),
            pytest.param(
                lambda n: "1. a\n\n" + "p\n\n7. x\n\n" * n, 6000, id="lists-that-go-on-from-none"
            ),
            pytest.param(
                lambda n: "x\n" + " \t\n\n" * n, 12_000, id="blank-lines-between-tabs-in-doubt"
            ),
            pytest.param(
                lambda n: "[r]: u\n5. a\n\n      c\n\n\n" * n, 3000, id="refused-items-with-code"
            ),
            pytest.param(
                lambda n: " " * n + ">>>\tx", 100_000, id="a-long-indentation-before-quote-marks"
            ),
            pytest.param(
                lambda n: "- " * n + ">>>\t 1. a",
                50_000,
                id="a-long-run-of-bullets-before-quote-marks",
            ),
            pytest.param(
                lambda n: "> \t" * n + "7. a", 33_000, id="a-long-run-of-tabbed-quote-marks"
            ),
            pytest.param(lambda n: "> " * n + "1. a", 50_000, id="a-long-run-of-quote-marks"),
            pytest.param(
                lambda n: "- [a]: b\nx\n" * n, 20_000, id="text-after-definitions-in-items"
            ),
            pytest.param(lambda n: "_x " * n, 200_000, id="unpaired-underscores-between-words"),
            pytest.param(lambda n: "_1" * n, 300_000, id="unpaired-underscores-between-digits"),
            pytest.param(lambda n: "_" + "<!--" * n, 8_000, id="open-comments-in-a-paragraph"),
            pytest.param(lambda n: "_" + "<?" * n, 16_000, id="open-instructions-in-a-paragraph"),
            pytest.param(lambda n: "## " + "<!--" * n, 8_000, id="open-comments-in-a-heading"),
        ],
    )
    def test_a_long_answer_takes_time_in_proportion_to_its_length(self, build, size):
        """
        GIVEN an answer of one repeated shape that makes a quadratic reader slow, made once at a
              sixteenth of its size and once at its full size
        WHEN the reader says what to break, each answer read at least three times and
             the shortest time kept
        THEN the time grows in proportion to the length
        """
        assert_linear_time(
            build, size, lambda answer: list_numbering.break_ranges(answer, _ORDINAL, _DATE)
        )
