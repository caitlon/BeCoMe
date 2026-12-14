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

from api.assistant.agent import list_numbering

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
    _case("a-backslash-break-and-a-space-after-a-bold-number", "**1.** \\ \nTitle",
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
        monkeypatch.setattr(list_numbering._ListReader, "read", lambda _reader: {0: reported})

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
        assert list_numbering._title_number(heading) == (0, "1")

    @pytest.mark.parametrize(
        "answer",
        [pytest.param(row.values[0], id=row.id) for row in _CORE],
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
