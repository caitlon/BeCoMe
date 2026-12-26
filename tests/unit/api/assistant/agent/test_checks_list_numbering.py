"""Tests for which numbers at the start of a line the number check reads (no network, no database).

A number is list numbering where the chat panel shows list numbering: the marker of a later item
of an ordered list when it is 1, equals the number the panel shows there (the first number plus
the item's index) or repeats the item before it, and the marker of a list's first item when it is
1, or equals or follows the last number of an earlier list at the same place in the nesting. A
list that opens at any other number (a year, a total) has that number checked, and so has a later
item off its place, and every number the panel shows as text: one that joins the paragraph before
it (``**3.**`` on such a line too), ``(3)``, one in code. A bold numbered title and a numbered
heading are text in the panel but follow a chain of their own: their number is checked unless it
is 1 or equals or follows the number of the last title that was not checked. The masked scan of
a turn (the answer with the copies of the names it repeats) must keep the numbering the plain
scan accepts, so that it reads no number the plain scan does not.
"""

import logging

import pytest

from api.assistant.agent import checks, list_numbering
from api.assistant.agent.checks import find_ungrounded_numbers, numbers_in, repeated_names
from tests.shared.emitted_records import _STANDARD_ATTRIBUTES
from tests.shared.helpers import captured_log_records
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.test_checks_copy_drops import _DECORATION, _sorted_out
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

_COUNTING = "Plan:\n1. First\n2. Second\n3. Third"
_TEN = "\n".join(f"{n}. Item" for n in range(1, 11))


def _case(name, answer, expected):
    """Build a row: the answer, checked against no grounding, gives the expected numbers."""
    return pytest.param(answer, expected, id=name)


# Items that are numbered as a list is: nothing is checked.
# fmt: off
_NUMBERING = [
    _case("counting-up", _COUNTING, []),
    _case("one-on-every-line", "1. A\n1. B\n1. C", []),
    _case("a-single-first-item", "1. Only", []),
    _case("a-number-repeated", "1. A\n2. B\n2. C", []),
    _case("ten-after-nine", _TEN, []),
    _case("nested-list-that-returns-to-the-outer-one", "1. A\n   1. X\n   2. Y\n   3. Z\n2. B", []),
    _case("sloppy-indentation-and-marks", "1. A\n2) B\n  3. C", []),
    _case("bullets-between-the-items", "1. A\n- Bullet\n2. B\n* Bullet\n3. C", []),
    _case("list-resumed-after-a-paragraph", "1. A\n2. B\n\nA paragraph of text.\n\n3. C", []),
    _case("closing-bracket-items", "1) A\n2) B\n3) C", []),
    _case("block-quote", "> 1. A\n> 2. B\n> 3. C", []),
    _case("block-quote-with-plain-lines-between", "> 1. A\n> Note\n> 2. B", []),
    _case("a-line-between-the-items-is-text-of-the-item", "1. a\nexplanation line\n2. b", []),
    _case("a-list-after-code-that-opens-at-one", "1. a\n\n---\n\n    code\n1. x", []),
    # The HTML guard starts at the first line that may start HTML: a list before it is numbering,
    # and a less-than sign that no tag follows starts nothing.
    _case("the-same-list-without-the-html-line", "1. a\n2. b", []),
    _case("a-list-before-an-html-line", "1. a\n2. b\n\n<div>", []),
    _case("a-less-than-sign-before-a-space-is-no-html", "1. a\n\n< x\n\n2. b", []),
    # Shapes that look like an item the panel refuses and are not: an item whose text is a
    # definition is not empty, a new item of a list above closes the item before it, and a
    # nested item after an empty one is no interruption.
    _case("an-item-whose-text-is-a-definition", "text\n1. [a]: b", []),
    _case("a-new-item-under-a-nested-list", "- A\n  1. X\n- 1. B", []),
    _case("a-quote-under-an-item-that-closes-a-nested-list", "- A\n  1. X\n- B\n> 1. Q", []),
    _case("an-empty-item-is-no-definition-that-a-nested-item-interrupts", "1.\n   1)", []),
    # The number a title starts with is numbering on a chain of its own: 1, or the last title's
    # number or one more.
    _case("bold-titles-that-count-up", "**1.** A\n\n**2.** B\n\n**3.** C", []),
    _case("a-bold-title-number-repeated", "**1.** A\n\n**2.** B\n\n**2.** C", []),
    _case("a-heading-number-repeated", "# 1. A\n\n# 2. B\n\n# 2. C", []),
    _case("bold-titles-with-the-number-inside-the-emphasis", "**1. A**\n\n**2. B**\n\n**3. C**",
          []),
    _case("underscore-and-single-emphasis-titles", "__1.__ A\n\n*2.* B\n\n_3._ C", []),
    _case("bracket-titles", "**1)** A\n\n**2)** B", []),
    _case("headings", "## 1. Intro\ntext\n## 2. Data\ntext\n## 3. Method", []),
    _case("a-heading", "## 1. Intro", []),
    _case("a-heading-with-bold-number", "### **1.** Method\n\n### **2.** Again\n\n### **3.** Next",
          []),
    _case("a-first-item-with-an-underline-under-it", "1. Intro\n========", []),
    _case("a-setext-title-after-a-heading", "# 1. A\n\n**2. Intro**\n========", []),
    _case("a-title-chain-across-headings-and-bold-paragraphs", "# 1. A\n\n**2.** B\n\n## 3. C", []),
    # Emphasis nests, and the number may sit inside any depth of it; the inline parse decides.
    _case("a-title-in-strong-and-emphasis", "***1. Title***", []),
    _case("a-number-in-strong-and-emphasis-before-the-text", "***1.*** Title", []),
    _case("a-title-in-underscore-strong-and-emphasis", "___1. Title___", []),
    _case("a-title-in-strong-around-emphasis", "**_1. Title_**", []),
    _case("a-title-in-emphasis-around-strong", "_**1. Title**_", []),
    _case("a-title-whose-strong-closes-after-a-backtick", "**1. `a**", []),
    _case("a-title-line-with-a-definition-like-start", "*1. [1]: x*", []),
    _case("a-title-with-a-number-after-a-gap-in-a-quote", "> **1. A**\n\n> **2. B**", []),
    _case("a-title-inside-an-item", "- **1. A**\n- **2. B**", []),
    _case("the-real-bold-titles-of-a-stored-answer",
          "**1. The Calculation Steps**\nAccording to the documentation\n\n"
          "**2. Se\u0159azen\u00ed expert\u016f podle t\u011b\u017ei\u0161t\u011b**\nVšechny", []),
    # Plain lists that go on after a gap, another closing mark, a nested list or a month name.
    _case("a-list-that-opens-at-the-number-the-last-one-ended-at", "1. A\n2. B\n\nNote\n\n2. C",
          []),
    _case("a-list-that-returns-with-another-closing-mark", "1. A\n2) B", []),
    _case("a-nested-list-in-each-item", "- A\n  1. X\n- B\n\n  2. Y", []),
    _case("a-list-goes-on-after-a-paragraph-of-the-item", "1. A\n\n   Sub\n\n2. B", []),
    _case("a-month-name-after-a-list-marker-leaves-the-list-alone",
          "1. kv\u011btna\n\n2. Million", []),
    _case("a-month-name-in-the-middle-of-a-list", "1. A\n\n2. kv\u011btna\n\n3. Million", []),
    # Just inside the nesting limit of the parser (20 levels), a list is still read.
    _case("a-quote-just-inside-the-parsers-limit", "> " * 19 + "1. a", []),
    _case("nesting-just-inside-the-parsers-limit", "- " * 9 + "1. a", []),
    # Plain lists: markers with no text, leading zeros, a count of its own for each list, and a
    # list that goes on after a blank line or an explanation line.
    _case("a-marker-with-nothing-after-it", "1.\n2. x", []),
    _case("an-empty-first-item", "1. \n", []),
    _case("leading-zeros", "01. A\n02. B", []),
    _case("every-list-has-its-own-count", "1. A\n2. B\n> 1. C\n> 2. D\n- 1. E\n- 2. F", []),
    _case("nine-digits-that-read-as-one", "000000001. A", []),
    _case("a-list-resumed-after-a-blank-line", "1. a\n2. b\n\n3. Million", []),
    _case("an-unindented-explanation-after-an-item", "1. a\nexplanation of a\n2. b", []),
]
# Numbers at the start of a line that are data: they are read as written.
_DATA = [
    _case("a-total-before-a-lowercase-word", "Total:\n5000. units", ["5000"]),
    _case("a-total-before-a-bracket", "Total:\n5000) units", ["5000"]),
    _case("a-year-behind-a-heading", "# 2027. Budget", ["2027"]),
    _case("a-total-in-a-block-quote", "> 5000. x", ["5000"]),
    _case("a-bold-total", "**5000.** units", ["5000"]),
    _case("a-two-digit-number-before-a-capital", "It is\n12. Units", ["12"]),
    _case("a-number-with-no-list-before-it", "Intro\n2. Alpha", ["2"]),
    # A list that opens above 1 and continues no earlier list: only its opening number is checked.
    _case("a-list-that-opens-at-three", "3. Alpha\n4. Beta\n5. Gamma", ["3"]),
    _case("a-list-that-opens-at-five", "5. Alpha\n6. Beta", ["5"]),
    _case("a-list-that-opens-at-zero", "0. A\n1. B", ["0"]),
    _case("an-empty-item-that-opens-above-one", "4. \n", ["4"]),
    _case("an-empty-item-after-a-blank-line", "x\n\n4.\n", ["4"]),
    _case("a-reported-opening-does-not-let-the-next-one-pass", "7. A\n\nText.\n\n8. B",
          ["7", "8"]),
    # A number that joins the paragraph before it is text there, whatever list came before.
    _case("total-joined-to-a-paragraph-after-a-list", "1. a\n2. b\n\nThe total is\n3. Million", ["3"]),
    _case("a-bold-line-that-joins-the-item", "1. a\n2. b\n**3.** Million", ["3"]),
    _case("a-line-joined-to-the-text-of-an-item", "- A\n  1. X\n- B\n  2. Y", ["2"]),
    _case("a-first-item-after-a-bold-title-is-no-list", "**1.** A\n2. B", ["2"]),
    # A list that opens above the last number of its own place is checked wherever it opens.
    _case("a-list-opened-after-a-blank-line", "1. a\n2. b\n\nNote.\n\n7. Million", ["7"]),
    _case("a-number-of-another-decoration", "1. A\n2. B\n> 3. Units", ["3"]),
    _case("a-number-two-quotes-deep-has-a-count-of-its-own", "> 1. A\n> 2. B\n\n> > 3. C", ["3"]),
    _case("a-number-two-bullets-deep-has-a-count-of-its-own", "- 1. A\n- 2. B\n\n- - 3. C", ["3"]),
    _case("a-closing-mark-that-starts-a-new-list-at-a-big-number", "1. A\n2. B\n42) C", ["42"]),
    # Where markdown-it opens a list that the panel's parser (micromark) reads as text, the number
    # is checked: an item that cannot interrupt a paragraph (a number that is not 1, an empty item)
    # cannot, whatever its depth on the line, and cannot after indented code or a definition.
    _case("an-empty-item-nested-in-a-line-that-interrupts-a-paragraph", "u\n- 1.", ["1"]),
    _case("a-nested-number-in-a-line-that-interrupts-a-paragraph",
          "- a\n\n  1. x\n  2. y\n\ntext\n- 3. z", ["3"]),
    _case("a-number-after-a-definition", "1. a\n\n[a]: b\n2. x", ["2"]),
    _case("a-number-after-indented-code", "1. a\n\n---\n\n    code\n2. x", ["2"]),
    _case("a-number-after-indented-code-and-a-blank-line", "1. a\n\n---\n\n    code\n\n2. x",
          ["2"]),
    # The text of a refused item is a paragraph, which the lines under it join.
    _case("a-refused-item-runs-on-over-the-lines-under-it", "u\n- 2. x\n**3.** y\n3. z",
          ["2", "3"]),
    _case("a-refused-item-and-a-title-under-it", "**1.** a\n\nu\n- 1.\n**2.** b", ["1", "2"]),
    _case("a-title-after-the-text-of-a-refused-item", "**1.** a\n\nu\n- 2. x\n\n**2.** b", ["2"]),
    _case("a-title-under-a-paragraph-held-in-a-quote", "**1.** a\n\n> u\n    x\n**2.** b", ["2"]),
    _case("a-title-under-code-that-follows-a-definition",
          "**1.** a\n\n[a]: b\n    code\n**2.** t", ["2"]),
    _case("an-item-in-the-lines-of-a-refused-list", "    e\n0. #\n\n\t1.", ["0", "1"]),
    # From a line that may start an HTML block to the end, nothing is numbering: the parsers
    # disagree on where such a block ends and what it swallows. The first three rows are deliberate
    # over-checks, the panel shows a list there. In the fourth the panel shows a bullet list and
    # the paragraph `1. t`, so the numbered title is over-checked too. The last two agree with the
    # panel: it shows text under a tag line in an item, and the 3 opens a list above 1. Numbers
    # before the line count as before.
    _case("an-html-line-before-a-list", "<div>\n\n1. a\n2. b", ["1", "2"]),
    _case("an-html-comment-line-before-a-list", "<!-- x -->\n\n1. a\n2. b", ["1", "2"]),
    _case("a-closing-tag-line-in-a-quote-before-a-list", "> </p>\n\n1. a\n2. b", ["1", "2"]),
    _case("an-html-line-under-an-item-before-a-title", "- a\n  <?x?>\n\n**1.** t", ["1"]),
    # The panel shows text under a tag line in an item, so reporting the 1 is right.
    _case("a-tag-line-under-an-item-paragraph", "* a\n<b>\n\t1. x", ["1"]),
    # The 3 opens a list above 1. The panel shows the heading `2. T` as the title that follows
    # the 1, so reporting its 2 is a deliberate over-check: without the tag line it is no number.
    _case("a-heading-line-after-an-html-line", "**1.** a\n\n3. b\n<b>\n# 2. T", ["3", "2"]),
    _case("the-same-heading-line-without-the-html-line", "**1.** a\n\n3. b\n# 2. T", ["3"]),
    # More shapes of a refused item, a definition and an empty item.
    _case("an-empty-item-then-a-definition-then-an-empty-item", "3.\n[a]:b\n1.", ["3", "1"]),
    _case("a-code-line-under-a-definition-takes-the-lines-after-it",
          "1. a\n\n[a]: b\n    code\n2. x", ["2"]),
    # Where the two parsers measure a prefix differently, the line is text. The first row is a
    # deliberate over-check, the panel shows a list. In the second the panel shows code. In the
    # third both sides read the same two lists, and the 2 opens one above 1.
    _case("an-indentation-that-mixes-tabs-and-spaces", "1. a\n\n \t1. b", ["1"]),
    _case("a-quote-marker-after-four-spaces", "1. a\n\n>\n    > 1. b", ["1"]),
    _case("a-tab-after-a-nested-marker", "> 1. \t2. x", ["2"]),
    _case("a-tab-after-a-marker-in-a-quote-makes-the-rest-code", "> > 99. \t**1.** x", ["99", "1"]),
    _case("an-empty-item-and-a-list-after-blank-lines", "0.\n\n\n1.\n\ntext\n\n2) x", ["0", "2"]),
    _case("a-no-break-space-after-a-heading-number", "# 1.\u00a0", ["1"]),
    _case("a-heading-ends-the-text-of-a-refused-item", "u\n- 2. x\n# 1. Intro", ["2"]),
    _case("a-fence-under-a-refused-item-runs-to-the-end", "    `\n2.\n   ~~~\n- 1.", ["2", "1"]),
    _case("a-later-item-after-a-refused-one-is-text", "1.\n[a]:b\n1.\n2.", ["1", "2"]),
    _case("a-fence-ends-the-text-of-a-refused-item", "u\n- 2. x\n```\n**3.** y\n```", ["2", "3"]),
    _case("a-list-after-the-text-of-a-refused-item", "u\n- 2. x\n\n3. z", ["2", "3"]),
    _case("an-empty-item-line-is-no-definition", "1.\n2)\n1.\n5.\n9.\n\n2)", ["5", "9", "2"]),
    _case("a-definition-inside-an-item", "0. [a]:b\n1)", ["0"]),
    _case("an-indented-line-in-code-looks-blank", "\t>\n1.", ["1"]),
    _case("an-indented-line-in-code-looks-blank-before-a-blank-line", "\t>\n\n1.", ["1"]),
    _case("a-later-item-under-a-tag-line", "1. _\n<b>\n.\n2.", ["2"]),
    _case("a-list-after-definition-lines-goes-on-the-list-above", "5. [a]:b\n[a]:b\n1. u\n2)",
          ["5", "2"]),
    _case("a-list-after-a-definition-and-a-blank-line-is-a-new-list", "3.\n[a]:b\n\n0.",
          ["3", "0"]),
    _case("a-code-line-under-a-paragraph-held-in-a-quote",
          "**1.** a\n\n> > u\n\t---\n**2.** b", ["2"]),
    _case("a-setext-heading-under-a-definition-that-ends-an-item",
          "**1.** a\n\n- b\n  [a]: c\nu\n=\n**2.** t", ["2"]),
    _case("a-setext-heading-under-an-empty-item-with-a-definition",
          "-\n\t[a]: b\nu\n=\n**1.** t", ["1"]),
    _case("a-title-under-a-definition-that-ends-an-item", "- a\n  [a]: b\n**1.** x", ["1"]),
    _case("a-title-under-a-definition-that-ends-a-quote", "**1.** a\n\n>[a]:b\nu\n>**2.** t",
          ["2"]),
    _case("a-title-under-the-code-of-a-tab-in-a-quote", "**1.** a\n\n>> * \t.\n**2.** t", ["2"]),
    # Beyond its nesting limit (20 levels, an item and its list one each) markdown-it leaves text,
    # which the panel may still show as a list: a deliberate over-check.
    _case("nesting-beyond-the-parsers-limit", "- " * 10 + "1. a", ["1"]),
    _case("quotes-beyond-the-parsers-limit", "> " * 20 + "1. a", ["1"]),
    # A title number that is not 1 and continues no title is checked, and does not move the chain.
    _case("a-lone-bold-number", "**7.** Million", ["7"]),
    _case("a-bold-title-that-skips", "**1.** A\n\n**4.** B", ["4"]),
    _case("a-reported-title-does-not-let-the-next-one-pass", "**7.** A\n\n**8.** B", ["7", "8"]),
    _case("a-title-chain-is-apart-from-the-list-chain", "1. A\n2. B\n\nText\n\n**3.** C", ["3"]),
    _case("a-list-chain-is-apart-from-the-title-chain", "**1.** A\n\n**2.** B\n\nText\n\n3. C",
          ["3"]),
    _case("a-heading-that-opens-above-one", "## 5. Data", ["5"]),
    _case("a-title-number-with-no-blank-after-the-emphasis", "**1.**Title", ["1"]),
    # Emphasis that never opens, or that closes elsewhere, makes no title.
    _case("a-strong-that-never-closes", "**1. Million", ["1"]),
    _case("an-emphasis-that-never-closes", "*1. Million", ["1"]),
    _case("an-emphasis-that-never-closes-before-a-definition-like-text", "*1. [1]: x", ["1"]),
    _case("a-bold-number-before-a-no-break-space", "**1.\u00a0x**", ["1"]),
    _case("a-heading-that-holds-only-a-number", "# 1.", ["1"]),
    _case("a-title-number-with-an-escaped-dot", "**1\\. Title**", ["1"]),
    _case("a-bold-number-in-the-middle-of-a-paragraph", "Intro\n\nSee **1.** Title", ["1"]),
    _case("a-bold-title-after-a-list-is-no-list-item", "1. a\n2. b\n\n**3.** Million", ["3"]),
    _case("a-nested-list-continues-no-list-outside-it", "1. A\n2. B\n\nText\n\n- c\n\n  3. d",
          ["3"]),
    _case("a-nested-list-continues-the-nested-list-before-it",
          "- A\n  1. X\n  2. Y\n\nText\n\n- B\n\n  3. Z", []),
    _case("a-number-with-leading-zeros-that-opens-no-list-after-text", "Intro\n\n007. A", ["007"]),
    _case("a-nine-digit-opening", "9" * 9 + ". B", ["9" * 9]),
    _case("windows-line-endings", "x\r\n1. A\r\n2. B\r\n5000. C", ["5000"]),
    # The panel shows a ``[n]:`` line as text, so it is a line of the paragraph a number joins.
    _case("a-reference-line-before-a-number", "1. a\n2. b\n\n[1]: u\n3. c", ["3"]),
    _case("a-reference-line-in-code-before-a-list", "```\n[1]: u\n```\n1. a\n2. b\n3. c", []),
    _case("a-bold-marker-at-the-start-of-a-paragraph", "Intro\n\n**3.** Million", ["3"]),
    _case("a-ten-digit-number-at-a-line-start", "1. A\n" + "1" * 10 + ". B", ["1" * 10]),
    _case("ten-digits-are-never-numbering", "0000000001. A", ["0000000001"]),
    # What is no marker for the parser is a number in text.
    _case("bracketed-items", "(1) A\n(2) B\n(3) C", ["1", "2", "3"]),
    _case("a-bracketed-number", "(3) Million", ["3"]),
    _case("bold-numbers-joined-to-the-first-line", "**1.** A\n**2.** B\n**3.** C", ["2", "3"]),
    _case("full-width-digits", "\uff11. Alpha\n\uff12. Beta", ["\uff11", "\uff12"]),
    _case("a-no-break-space-after-the-marker", "1.\u00a0Million", ["1"]),
    # A marker that is numbering is broken off from the text after it, so markers that run on are
    # no ordinal with what follows them; a marker that starts a dotted date is kept whole, and the
    # date step drops the date.
    _case("a-date-after-a-marker-is-dropped", "1. 2. 2027", []),
    # Code is text: the numbers in it are checked.
    _case("a-numbered-line-in-fenced-code", "```\n1. a\n2. b\n3. c\n```", ["1", "2", "3"]),
    _case("a-tilde-fence", "~~~\n1. a\n2. b\n~~~", ["1", "2"]),
    _case("a-numbered-line-in-indented-code", "Intro\n\n    1. a\n    2. b", ["1", "2"]),
    _case("a-marker-after-a-tab-or-a-bullet-is-code", "-     1. foo", ["1"]),
    _case("tabs-after-a-marker-make-its-text-code", "1.\t\t1. foo", ["1"]),
    # Other numbers at the start of a line that are text: after an HTML line, in an unclosed
    # bracket, with leading zeros or in full-width digits.
    _case("a-marker-in-an-html-block", "<search> text\n1. foo", ["1"]),
    _case("a-bracketed-number-with-no-closing-bracket", "(1. Alpha", ["1"]),
    _case("a-number-with-leading-zeros-that-opens-no-list", "007. A", ["007"]),
    _case("full-width-total", "\uff15\uff10\uff10\uff10. Units", ["\uff15\uff10\uff10\uff10"]),
    # The text after a marker is read again as the parser reads it: a list, a date, an ordinal
    # or a plain number, inside the item or inside a quote or a bullet; then a quote after a list,
    # and a rule.
    _case("a-marker-whose-text-is-a-list-opening-above-one", "1. 2. foo", ["2"]),
    _case("a-marker-whose-text-is-a-full-width-marker", "1. \uff12. foo", ["\uff12"]),
    _case("a-date-after-a-numbering-marker-is-no-number", "1. 2. 3. 2027", []),
    _case("a-marker-whose-text-starts-a-date", "3. 1. 5. 2027", ["3"]),
    _case("a-marker-before-an-ordinal-does-not-join-it", "2. 1. kroku", ["2"]),
    _case("markers-then-a-month-that-is-an-ordinal", "3. 5. kv\u011btna", ["3"]),
    _case("a-marker-before-a-number", "3. 1. 42", ["3", "42"]),
    _case("a-quote-marker-before-a-number", ">1. 50", ["50"]),
    _case("a-bullet-marker-before-a-number", "- 1. 50", ["50"]),
    _case("a-list-in-a-quote-after-a-list", "1. A\n\n> 2. B", ["2"]),
    _case("a-marker-before-a-rule", "1. - - -", []),
    # A later item is numbering only where its number is its place, 1 or a repeat; any other is
    # checked.
    _case("a-later-item-written-with-a-number-off-its-place", "1. A\n2. B\n42. C", ["42"]),
    _case("a-number-the-list-does-not-reach", "1. A\n2. B\n3. C\n4. D\n5. E\n3. Units", ["3"]),
    _case("a-number-that-skips-ahead", "1. A\n2. B\n4. Units", ["4"]),
    _case("a-new-item-of-the-list-above", "1. .\n0. 1.", ["0"]),
    _case("a-list-goes-on-after-a-nested-bullet", "1. A\n   - sub\n\n42. B", ["42"]),
    _case("a-later-item-with-another-closing-mark-opens-no-new-count", "1. A\n42. B\n3) C", ["42"]),
    _case("a-nine-digit-later-item-is-checked", "1. A\n999999999. B", ["999999999"]),
    _case("an-off-place-number-after-a-later-item", "1. A\n2. B\n42. C\n43. D", ["42", "43"]),
    _case("a-date-right-after-a-numbering-marker-is-dropped", "1. 3. 2027", []),
    # A number the check reads that starts a dotted date keeps it whole, and a later item that is
    # off its place is checked whatever list it is in.
    _case("a-repeat-of-an-off-place-number", "1. A\n2. B\n42. C\n42. D", ["42"]),
    _case("a-date-after-a-reported-opening-with-a-month-name", "9. 11. 1989 padla ze\u010f", []),
    _case("a-date-after-a-reported-opening-with-a-capital", "12. 3. 2027 Kickoff", []),
    _case("a-date-after-a-heading-number", "## 12. 3. 2027 Kickoff", []),
    _case("a-date-in-a-bold-title", "**12. 3. 2027** zah\u00e1jen\u00ed", []),
    _case("a-dotted-date-at-the-start-of-a-line-is-the-date", "3. 5. 2027", []),
    # A date has a year from 1000 to 2199, a day up to 31 and a month up to 12. Outside them the line
    # is a list inside a list, whose text is a number to check.
    _case("a-nested-list-before-an-amount", "1. 1. 7001", ["7001"]),
    _case("a-nested-list-that-opens-at-two-before-an-amount", "1. 2. 7001", ["2", "7001"]),
    _case("a-nested-list-that-opens-at-nine-before-an-amount", "9. 9. 7001", ["9", "7001"]),
    _case("a-nested-list-in-a-later-item-before-an-amount", "1. a\n2. 3. 7001", ["3", "7001"]),
    _case("a-nested-list-before-an-amount-with-zeros", "1. 1. 0001", ["0001"]),
    _case("a-nested-list-in-a-heading-before-an-amount", "## 1. 1. 7001", ["1", "7001"]),
    _case("a-nested-list-that-opens-past-the-months", "1. 13. 2027", ["13", "2027"]),
    _case("a-list-that-opens-past-the-days", "32. 1. 2027", ["32", "2027"]),
    # A date keeps its no-break spaces at the start of a line, where a dot before one opens no list.
    _case("a-date-with-no-break-spaces", "17.\u00a05.\u00a02027 Kickoff", []),
    _case("a-date-with-a-no-break-space-before-its-year", "17. 5.\u00a02027 Kickoff", []),
    _case("a-date-with-a-no-break-space-before-its-month", "1.\u00a05. 2027 Kickoff", []),
    _case("a-no-break-space-before-a-year-that-an-iso-date-takes", "3. 1.\u00a02027-05-17", ["3", "1"]),
    # A part of the date may be a character reference, and the date may open emphasis.
    _case("a-date-with-a-reference-to-a-space", "17. 5.&nbsp;2027 Kickoff", []),
    _case("a-date-with-a-reference-to-a-digit", "17. 5. &#50;027 x", []),
    _case("a-date-with-a-reference-to-nothing", "17. 5.&shy; 2027 x", []),
    _case("a-date-of-references-after-numbering", "1. 5.&#160;2027 x", []),
    _case("an-amount-after-a-reference-to-a-space", "1. 1.&nbsp;7001", ["1", "7001"]),
    _case("a-reference-that-is-not-finished", "17. 5.&nbsp2027 x", ["17", "5"]),
    _case("numbering-before-a-reference-that-is-not-finished", "1. 5.&nbsp2027 x", ["5"]),
    _case("a-name-that-ends-late-is-no-reference", "1. 5.&nbsp2027; x", ["5"]),
    _case("a-reference-to-a-control-is-no-space", "1. 5.&#1;2027 x", ["5", "2027"]),
    _case("a-list-after-a-date-with-a-reference", "1. 5.&nbsp;2027\n\np\n\n2. x", ["2"]),
    _case("a-title-after-a-date-in-emphasis", "_1. 2. 2027_ a\n\n**2. X** b", ["2"]),
    _case("a-date-that-opens-an-underscore-emphasis", "_4. 11. 1989 a_", []),
    _case("a-date-in-a-bold-underscore-title", "__12. 3. 2027__ Kickoff", []),
    _case("an-amount-in-an-underscore-emphasis", "_1. 1. 7001 a_", ["1", "7001"]),
    # A year behind a blank is eaten by an ISO date that starts there, and a year joined to its dot
    # is not.
    _case("an-iso-date-eats-the-year-of-a-dotted-one", "1. 3. 2027-05-17 Plan", ["3"]),
    _case("an-iso-form-outside-the-calendar-eats-no-year", "1. 3. 2027-13-17 Plan", ["13", "17"]),
    _case("a-year-joined-to-its-dot-is-no-iso-date", "1. 1.2027-05-17", ["05", "17"]),
    _case("a-year-joined-to-its-dot-after-an-opening", "3. 5.2027-05-17", ["05", "17"]),
    # A fifth digit makes the year no year, joined to its dot or after a blank.
    _case("a-year-of-five-digits-joined-to-its-dot", "1. 2.20277 x", ["2.20277"]),
    _case("a-year-of-five-digits-after-a-blank", "1. 2. 20277 x", ["2", "20277"]),
    # A digit after the day of an ISO date makes it none, as it does anywhere else in the text.
    _case("an-iso-date-with-a-digit-after-it-eats-nothing", "1. 3. 2027-05-170", ["05", "170"]),
    _case("an-iso-date-with-an-eight-after-it-eats-nothing", "1. 2. 2027-05-178", ["05", "178"]),
    _case("a-refused-list-and-a-year-after-a-star-line", "\t *\n2. a\n\n    1.\n    2027. Million",
          ["2", "1", "2027"]),
    _case("a-refused-list-and-a-year-after-a-definition",
          "[a]: b\n5. a\n2) b\n\n    1.\n    2027. Million", ["5", "2", "1", "2027"]),
    _case("a-refused-list-and-a-year-after-code", "    d\n0)\n2. b\n\n    1.\n    2027. Million",
          ["0", "2", "1", "2027"]),
    _case("a-refused-list-and-a-year-after-a-tab-line", "\t a\n0. a\n\n\t1.\n\t2027. Million",
          ["0", "1", "2027"]),
    _case("a-year-after-four-quote-marks-and-a-tab", ">>>>\t 1. a\n>>>>\t 2027. Million",
          ["1", "2027"]),
    _case("a-fence-in-a-refused-list-hides-the-rest", "    t\n5. o\n\n   ```\n\n>1.", ["5", "1"]),
    _case("a-definition-and-an-empty-item-after-a-blank-line", "- [a]:b\n[0]:u\n\n  2.\n0.",
          ["2", "0"]),
    _case("a-later-item-on-a-cut-line-counts-for-the-list", ":\n1. 1.\n2.\n1.\n>\n2.", ["1", "2"]),
    # A list marker that splits a bracket group does not turn it into a citation.
    _case("a-bracket-group-that-a-numbering-marker-splits-is-no-citation",
          "1. Range [5\n2. 7]", ["5", "7"]),
    _case("a-bracket-group-that-a-marker-after-a-comma-splits-is-no-citation",
          "Scores [5,\n1. 7]", ["5", "7"]),
    _case("a-bracket-group-split-by-a-reported-marker-is-no-citation",
          "Scores [5\n9. 7]", ["5", "9", "7"]),
    # The break that takes a marker out leaves a line break, so a minus after it is a sign.
    _case("a-minus-after-a-numbering-marker-is-a-sign", "1. -5 degrees", ["-5"]),
    _case("a-date-after-a-numbering-marker-and-a-year", "1. 2. 2027 Kickoff", []),
    _case("a-minus-after-a-later-marker-is-a-sign", "1. A\n2. -7 points", ["-7"]),
]
# fmt: on


class TestWhichNumbersAreListNumbering:
    """A number at the start of a line is numbering only as part of a list."""

    @pytest.mark.parametrize(("answer", "expected"), _NUMBERING)
    def test_the_numbers_of_a_list_are_not_checked(self, answer, expected):
        """
        GIVEN a list whose items count up, repeat a number, nest, resume after a paragraph, or
              carry markdown decoration, and a grounding with no digits
        WHEN the numbers are checked
        THEN no item number is reported
        """
        assert find_ungrounded_numbers(answer, ["no digits"]) == expected

    @pytest.mark.parametrize(("answer", "expected"), _DATA)
    def test_any_other_number_at_the_start_of_a_line_is_checked(self, answer, expected):
        """
        GIVEN a number at the start of a line that opens no list and follows no item (a year,
              a total, a list that does not open at 1), and a grounding with no digits
        WHEN the numbers are checked
        THEN the number is reported as written
        """
        assert find_ungrounded_numbers(answer, ["no digits"]) == expected

    def test_a_number_at_the_start_of_a_line_that_the_grounding_holds_is_grounded(self):
        """
        GIVEN a total at the start of a line that the grounding holds
        WHEN the numbers are checked
        THEN nothing is reported
        """
        assert find_ungrounded_numbers("Total:\n5000. units", ["the total is 5000"]) == []

    def test_a_number_that_is_not_numbering_does_not_move_the_count(self):
        """
        GIVEN a list, a list that opens at a total, and a list that follows the first list's
              last number but not the total's
        WHEN the numbers are checked
        THEN the total is reported, and the list that follows the first list is not
        """
        answer = "1. A\n2. B\n\nTotal:\n\n5000. Total\n5001. Next\n\nMore:\n\n3. C"

        assert find_ungrounded_numbers(answer, []) == ["5000"]

    def test_a_long_digit_run_at_the_start_of_a_line_is_read_as_a_number(self):
        """
        GIVEN a run of 4400 digits at the start of a line
        WHEN the numbers are checked
        THEN it is reported once, whole
        """
        digits = "9" * 4400

        assert find_ungrounded_numbers(f"{digits}. Units", []) == [digits]


def _indented_lines(characters):
    """Build lines of one number each, indented one space more than the line before, to a length.

    The indent grows by a space per line, so the number of lines grows with the square root of
    the length. A reader quadratic in the characters is caught, one quadratic only in the lines
    is not: that follows from the shape.
    """
    lines = []
    length = 0
    while length + len(lines) + 5 <= characters:
        lines.append(" " * (len(lines) + 1) + "1. a")
        length += len(lines) + 4
    return "\n".join(lines)


class TestALongBlockHasNoTitle:
    """The number a block starts with is a title's only when the block is of a title's length."""

    @pytest.mark.parametrize("opening", ["**1. Title** ", "## 1. Title "])
    @pytest.mark.parametrize(("length", "reported"), [(4000, []), (4001, ["1"])])
    def test_the_number_of_a_block_over_the_limit_is_checked(self, opening, length, reported):
        """
        GIVEN a paragraph and a heading that start with a title number, at the limit of 4,000
              characters (the marks of the heading are no part of its text) and one over it
        WHEN the numbers are checked
        THEN the number is a title's at the limit and is checked over it
        """
        text = opening.removeprefix("## ")

        answer = opening + "a" * (length - len(text))

        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize(
        ("titles", "reported"),
        [
            (["**1. A** b", "**2. C** " + "a" * 4000, "**3. D** b"], ["2", "3"]),
            (["**1. A** b", "**1. C** " + "a" * 4000, "**2. Million** b"], ["1", "2"]),
            (["**1. A** b", "*c* " + "a" * 4000, "## 2. Million"], ["2"]),
            (["**1. A** b", "c " + "a" * 4000, "**2. D** b"], []),
        ],
        ids=["a-title", "a-title-that-starts-again", "emphasis", "plain-text"],
    )
    def test_no_title_goes_on_from_one_before_a_long_block(self, titles, reported):
        """
        GIVEN a title, a block over the limit, and a title with the next number
        WHEN the numbers are checked
        THEN the number after a block that may have had a title is checked, and one after a
             paragraph that cannot have one goes on
        """
        assert find_ungrounded_numbers("\n\n".join(titles), []) == reported


class TestTooManyQuotes:
    """A text whose quotes cost too much to read has every number of it checked."""

    @pytest.mark.parametrize(
        ("text", "number"),
        [
            ("1. A\n2. Million", "2"),
            ("The budget is [700](\nu).", "700"),
            ("The budget is [700][\na].", "700"),
            ("The range is [20-30](\nu).", "30"),
            ("The total is [see](7000).", "7000"),
            ("Paid on 9. 11. 1989.", "1989"),
            ("Paid on 2027-05-17.", "2027"),
            ("Ve 2. kroku", "2"),
            ("42. - 1. kroku", "42"),
            ("COVID-19", "19"),
            ("&#55;000", "7000"),
            ("`&#55;000`", "55"),
            ("_7000_", "7000"),
            ("7**0**0", "700"),
            ("5*6", "6"),
            ("**-5**", "-5"),
            ("7000http://a.b/", "7000"),
            ("&#55;000http://a.b/", "7000"),
            ("&#55;000&#8238;x", "7000"),
            ("1. 2. 2027.12. 11. 2026", "12"),
            ("GPT-4 128 000", "128 000"),
            ("v1.2.35 000", "000"),
            ("gpt-4 128 000", "4"),
        ],
    )
    def test_each_of_its_numbers_is_reported(self, text, number):
        """
        GIVEN an answer with many short quotes, and a number that the check leaves out elsewhere, as
              the text of a link, a citation, a date or numbering, or that marks, a date or a name
              stand beside or around
        WHEN the numbers are checked against a source that holds it
        THEN the number is reported
        """
        answer = f"{text}\n\n" + "> #\na\n" * 100

        assert number in find_ungrounded_numbers(answer, [f"values: {number}"])

    @pytest.mark.parametrize(
        "text",
        [
            "[a]: b\n<a>\nThe budget is [700](\nu).\n",
            "- [a]: b\n<a>\nThe budget is [700](\nu).\n",
        ],
    )
    def test_quotes_that_only_one_reading_of_a_definition_has_count_too(self, text):
        """
        GIVEN an answer whose definition, read as one, puts the quotes after it in a block of HTML,
              and read as text does not
        WHEN the numbers are checked
        THEN the number in it is reported
        """
        assert "700" in find_ungrounded_numbers(text + "> #\n#\n" * 100, [])

    def test_a_copy_of_a_name_hides_none_of_them(self):
        """
        GIVEN an answer with many short quotes that repeats a name with a number
        WHEN the numbers are checked with the name as a copy
        THEN the number is reported
        """
        answer = "Plan 7\n\n" + "> #\na\n" * 100

        assert find_ungrounded_numbers(answer, [], copies=["Plan 7"]) == ["7"]

    @pytest.mark.parametrize(
        ("quotes", "too_many"),
        [
            ("> a\n" * 6, False),
            ("> a\n" * 7, True),
            ("> #\na\n> #\na\n", False),
            ("> #\na\n> #\na\n> #\n", True),
            ("> a\n\n" * 6, False),
            ("> a\n\n" * 7, True),
            ("- a > b\n" * 9, False),
        ],
    )
    def test_the_lines_that_its_quotes_look_through_are_counted(
        self, quotes, too_many, monkeypatch
    ):
        """
        GIVEN a limit of six lines, and quotes that look through as many or through more, each up to
              the next blank line
        WHEN the text is asked about
        THEN it has too many quotes only over the limit, and a mark inside a line opens none
        """
        monkeypatch.setattr(list_numbering, "_QUOTE_LINES_LIMIT", 6)
        clear_text_caches()

        assert list_numbering.has_too_many_quotes(quotes) is too_many
        clear_text_caches()

    def test_as_grounding_it_supports_no_number(self):
        """
        GIVEN a source text that holds 7000, alone and with many short quotes under it
        WHEN an answer with 7000 is checked against it
        THEN the first supports the number and the second does not
        """
        source = "The total is 7000.\n\n"

        assert find_ungrounded_numbers("7000", [source + "> #\na\n"]) == []
        assert find_ungrounded_numbers("7000", [source + "> #\na\n" * 100]) == ["7000"]

    def test_a_source_with_them_is_logged_once(self):
        """
        GIVEN a source text with many short quotes
        WHEN an answer is checked against it twice
        THEN one warning names the event and says that it is a source
        """
        clear_text_caches()
        with captured_log_records("api.assistant.agent.checks") as records:
            for _ in range(2):
                find_ungrounded_numbers("7000", ["7000\n\n" + "> #\na\n" * 102])

        (record,) = records
        assert vars(record)["event"] == "assistant_list_numbering_unread"
        assert vars(record)["reason"] == "too_many_quotes_in_source"

    def test_long_quotes_are_no_such_text(self):
        """
        GIVEN an answer with long quotes, some of them nested or with lines that lack the mark
        WHEN the numbers are checked
        THEN the list in it is read as numbering
        """
        quotes = "> a\n> b\nc\n>> d\n\n" * 300 + "> a\n" * 2000

        assert find_ungrounded_numbers(f"{quotes}\n1. A\n2. B", []) == []

    def test_it_is_logged_once(self):
        """
        GIVEN an answer with many short quotes
        WHEN the numbers are checked three times, as the service does
        THEN one warning names the event and the reason
        """
        clear_text_caches()
        with captured_log_records("api.assistant.agent.checks") as records:
            for _ in range(3):
                find_ungrounded_numbers("> #\na\n" * 101, [])

        (record,) = records
        assert vars(record)["event"] == "assistant_list_numbering_unread"
        assert vars(record)["reason"] == "too_many_quotes"


class TestNumberingIsReadInLinearTime:
    """Long lists of one shape are read in time that grows with their length."""

    @pytest.mark.parametrize(
        ("build", "size"),
        [
            pytest.param(lambda n: "1. a\n" * n, 20_000, id="the-first-number-on-every-line"),
            pytest.param(
                lambda n: "\n".join(f"{i}. a" for i in range(1, n)), 15_000, id="counting-up"
            ),
            pytest.param(_indented_lines, 98_774, id="every-indent"),
            pytest.param(
                lambda n: "\n".join(f"{i}. a" for i in range(5000, 5000 + n)),
                15_000,
                id="data-numbers",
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
                lambda n: "1. " * n + ">>", 33_000, id="a-long-run-of-markers-before-quote-marks"
            ),
            pytest.param(lambda n: "> #\na\n" * n, 2_000, id="short-quotes-of-a-heading"),
            pytest.param(lambda n: "> - ***\na\n" * n, 1_500, id="short-quotes-of-a-list"),
            pytest.param(lambda n: "[a]: b\n    a\n" * n, 4_000, id="definitions-before-code"),
            pytest.param(lambda n: "1. [a]: b\n[a]: b\n" * n, 3_000, id="definitions-in-lists"),
            pytest.param(
                lambda n: "- x\n" + "\n" * n + "[a]: b\n- x\n" * n, 6_000, id="lists-after-blanks"
            ),
        ],
    )
    def test_a_long_list_takes_time_in_proportion_to_its_length(self, build, size):
        """
        GIVEN a list of about 100 000 characters, with one number or a new indentation per line,
              made once at a sixteenth of its size and once at its full size
        WHEN the numbers are checked, and the shortest time of each size counts
        THEN the time grows in proportion to the length
        """

        def read(text):
            clear_text_caches()
            find_ungrounded_numbers(text, [text])

        assert_linear_time(build, size, read)


class TestTheSourcesOfATurnAreReadOnce:
    """The checks of one turn share what they read from the sources."""

    def test_a_second_answer_against_the_same_sources_reads_none_again(self):
        """
        GIVEN two answers and the same sources in lists of their own, one source twice
        WHEN both are checked, and a third answer against other sources
        THEN the sources are read once for the first two, and each answer gets its own report
        """
        clear_text_caches()

        first = find_ungrounded_numbers("5 and 7", ["5 of 9", "5 of 9"])
        second = find_ungrounded_numbers("9 and 8", ["5 of 9", "5 of 9"])
        third = find_ungrounded_numbers("5", ["7"])

        assert (first, second, third) == (["7"], ["8"], ["5"])
        assert (checks._grounding.cache_info().hits, checks._grounding.cache_info().misses) == (
            1,
            2,
        )


# A surrogate pair split in two: in a Python string, two lone surrogates.
_SURROGATES = chr(0xD83D) + chr(0xDE00)


class TestAnAnswerTheReaderCannotRead:
    """An answer that makes the markdown parser raise is checked as plain text."""

    def test_it_has_no_open_block_of_html(self):
        """
        GIVEN an answer with a lone surrogate, and a reference after a declaration in a far quote
        WHEN the numbers are checked
        THEN the reference is read decoded alone, as no block of the answer is known
        """
        answer = f"x {_SURROGATES}\n\n    > > <!x &#55;000"

        assert find_ungrounded_numbers(answer, []) == ["7000"]

    def test_a_source_the_parser_cannot_read_still_supports_a_number(self):
        """
        GIVEN a source with a quote and a lone surrogate, which the parser cannot read
        WHEN an answer with its number is checked against it
        THEN the source supports the number, as it is not one with too many quotes
        """
        source = f"> The total is 7000 {_SURROGATES}"

        assert find_ungrounded_numbers("It is 7000.", [source]) == []
        assert find_ungrounded_numbers("It is 7001.", [source]) == ["7001"]

    @pytest.mark.parametrize(
        "answer",
        [
            pytest.param(f"[a]: {_SURROGATES}\n\n1. A\n2027. Million", id="a-definition"),
            pytest.param(f"[x]({_SURROGATES})\n\n1. A\n2027. Million", id="an-inline-link"),
            pytest.param(f"1. A\n2027. Million {_SURROGATES}", id="plain-text"),
        ],
    )
    def test_every_number_at_a_line_start_is_checked(self, answer):
        """
        GIVEN an answer with a split surrogate pair (two lone surrogates in a Python string)
              anywhere in the answer, a link destination among them, which the parser refuses
        WHEN the numbers are checked
        THEN nothing is raised and the numbers at the start of its lines are reported
        """
        assert find_ungrounded_numbers(answer, []) == ["1", "2027"]

    @pytest.fixture(autouse=True)
    def _fresh_reading(self):
        """Forget the readings kept from earlier tests, so each one parses and logs afresh."""
        checks._list_breaks.cache_clear()

    def test_the_failure_is_logged_once_for_one_answer(self):
        """
        GIVEN an answer the parser refuses, whose numbers are checked three times, as a turn does
        WHEN the numbers are checked
        THEN one warning is written for the answer, not one for each reading
        """
        answer = f"[a]: {_SURROGATES}\n\n1. A\n2027. Million"

        with captured_log_records("api.assistant.agent.checks") as records:
            for _ in range(3):
                find_ungrounded_numbers(answer, [])

        assert len(records) == 1

    def test_the_kept_readings_do_not_grow_without_bound(self):
        """
        GIVEN many distinct answers
        WHEN each is read for its list numbering
        THEN the readings kept stay within the cache's size, which has one
        """
        for number in range(checks._list_breaks.cache_info().maxsize * 3):
            checks._list_breaks(f"1. A\n{number}. B")

        info = checks._list_breaks.cache_info()
        assert info.maxsize is not None
        assert info.currsize <= info.maxsize

    def test_the_failure_is_logged_without_the_answer(self):
        """
        GIVEN an answer the parser refuses
        WHEN the numbers are checked
        THEN one warning names the event and the error type, and holds none of the answer
        """
        answer = f"[a]: {_SURROGATES}\n\n1. A secret\n2027. Million"

        with captured_log_records("api.assistant.agent.checks") as records:
            find_ungrounded_numbers(answer, [])

        (record,) = records
        # A handler on the logger can add ``asctime``, and the context filter ``request_id`` and
        # ``user_id``: none of them is a field of the record's own.
        left_out = _STANDARD_ATTRIBUTES | {"request_id", "user_id"}
        added = {key: value for key, value in vars(record).items() if key not in left_out}
        message = record.getMessage()
        assert record.levelno == logging.WARNING
        assert added == {
            "event": "assistant_list_numbering_unread",
            "reason": "UnicodeEncodeError",
        }
        assert record.exc_info is None
        assert "secret" not in message
        assert "2027" not in message


# A name that covers numbering the plain scan accepts: the masked scan keeps the marker, so the
# next items are numbered there as in the plain scan. (answer, name)
# fmt: off
_NAME_COVERS_A_MARKER = [
    pytest.param("1. Budget plan\n2. Next\n3. Last", "1. Budget plan", id="name-starts-with-the-number"),
    pytest.param("Plan\n1. Alpha\n2. Beta", "Plan\n1", id="name-ends-in-the-number-of-the-marker"),
    pytest.param("Plan\n1) Alpha\n2) Beta\n3) Gamma", "Plan\n1", id="name-before-a-closing-bracket-item"),
    pytest.param("> 1. Budget plan\n> 2. Next\n> 3. Last", "> 1. Budget plan", id="decorated-name"),
    pytest.param("Budget plan\n1. Alpha\n2. Beta", "Budget plan\n1. Alpha", id="name-covers-the-item"),
    pytest.param("Plan\n1. A\n2. B", "Plan\n1.", id="name-ends-at-the-closing-mark"),
    pytest.param("### 1. Budget plan\n### 2. Next\n### 3. Last", "### 1. Budget plan",
                 id="heading-name-starts-with-the-number"),
    pytest.param("Alpha\n1. Budget plan\n2. Next\n3. Last", "Alpha\n1. Budget plan",
                 id="name-reaches-back-over-a-line"),
]
# fmt: on


class TestACopyThatCoversNumbering:
    """A copy of a name that holds the number of a list item leaves the list as it was."""

    @pytest.mark.parametrize(("answer", "name"), _NAME_COVERS_A_MARKER)
    def test_the_masked_scan_reads_the_list_as_the_plain_scan_does(self, answer, name):
        """
        GIVEN a numbered list in which one name that the answer repeats holds the number of an
              item, and the items that follow it
        WHEN the answer is checked with the name as a copy
        THEN the later items are numbering there as well: no number is read
        """
        assert find_ungrounded_numbers(answer, []) == []
        assert find_ungrounded_numbers(answer, [], copies=[name]) == []

    @pytest.mark.parametrize(("answer", "name"), _NAME_COVERS_A_MARKER)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_check_of_a_turn_lists_no_number(self, answer, name, kind):
        """
        GIVEN the same answer and name, shown to the model as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN no list holds a number
        """
        assert _sorted_out(answer, **{kind: [name]}) == ([], [], [])

    def test_a_name_that_covers_a_total_at_the_start_of_a_line_holds_it(self):
        """
        GIVEN a total at the start of a line that a name the answer repeats holds
        WHEN the answer goes through the number check of a turn
        THEN the total is listed as the name's, in the list of the name's kind, and is not lost
        """
        answer = "Budget\n5000. units"

        assert find_ungrounded_numbers(answer, []) == ["5000"]
        assert _sorted_out(answer, project=["Budget 5000"]) == ([], ["5000"], [])
        assert _sorted_out(answer, expert=["Budget 5000"]) == ([], [], ["5000"])

    def test_a_name_that_opens_with_a_number_holds_it_unless_it_is_a_first_item(self):
        """
        GIVEN a name that opens with 6, and a name that opens with 1
        WHEN the numbers the names hold are read
        THEN the first holds 6 and the second none: read alone, a leading 1 is list numbering
        """
        assert numbers_in(["6. Plan"]) == {"6"}
        assert numbers_in(["1. Plan"]) == set()

    def test_a_number_that_a_repeated_name_holds_is_listed_as_the_names(self):
        """
        GIVEN an expert's name that opens with 6, repeated by the answer
        WHEN the answer goes through the number check of a turn
        THEN 6 is listed as the expert's: not ungrounded, and not lost
        """
        assert _sorted_out("See 6. Plan now.", expert=["6. Plan"]) == ([], [], ["6"])

    def test_a_list_number_alone_in_a_name_is_read_in_the_answer_as_it_is_there(self):
        """
        GIVEN a name that opens with a first item's number, and an answer that writes it in a
              sentence, where it is no list item
        WHEN the answer goes through the number check of a turn
        THEN the number is ungrounded: the name read alone holds none
        """
        answer = "See 1. Plan now."

        assert numbers_in(["1. Plan"]) == set()
        assert repeated_names(answer, ["1. Plan"]) == ["1. Plan"]
        assert _sorted_out(answer, expert=["1. Plan"]) == (["1"], [], [])


# A name that starts at a list marker is a copy where the answer writes it, as ``repeated_names``
# finds it: the digits of the name are the name's, and the markers around it are read as they are
# without the copy. (answer, name, plain scan, name list)
# fmt: off
_NAME_STARTS_AT_A_MARKER = [
    pytest.param("1. Alpha 500\n2. Next\n3. Last", "1. Alpha 500", ["500"], ["500"],
                 id="numbering-marker-then-a-number"),
    pytest.param("3. Alpha\n4. Beta", "3. Alpha", ["3"], ["3"],
                 id="reported-opening-beside-a-later-item"),
    pytest.param("3. Alpha 500\n4. Beta", "3. Alpha 500", ["3", "500"], ["3", "500"],
                 id="reported-opening-and-a-number"),
    pytest.param("1. 4. 2027-05-17 Plan 1", "1. 4. 2027-05-17 Plan 1", ["4", "1"], ["4", "1"],
                 id="markers-and-a-date-in-the-name"),
    pytest.param("Intro\n\n1. A\n2. Alpha 500\n", "2. Alpha 500", ["500"], ["500"],
                 id="later-item-that-starts-the-name"),
]
# fmt: on


class TestANameThatStartsAtAMarker:
    """A copy may hold the marker of a list item, and the structure around it does not change."""

    @pytest.mark.parametrize(("answer", "name", "plain", "named"), _NAME_STARTS_AT_A_MARKER)
    def test_the_masked_scan_reads_nothing_the_name_holds(self, answer, name, plain, named):
        """
        GIVEN an answer whose list has an item that starts with a name, marker included
        WHEN it is checked plain and with the name as a copy
        THEN the plain scan reads the name's numbers, and the masked scan none of them
        """
        assert find_ungrounded_numbers(answer, []) == plain
        assert find_ungrounded_numbers(answer, [], copies=[name]) == []

    @pytest.mark.parametrize(("answer", "name", "plain", "named"), _NAME_STARTS_AT_A_MARKER)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_numbers_of_the_name_are_listed_as_the_names(
        self, answer, name, plain, named, kind
    ):
        """
        GIVEN the same answer and name, shown to the model as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN the numbers the name holds are in the list of its kind and none is ungrounded
        """
        listed = (named, []) if kind == "project" else ([], named)

        assert _sorted_out(answer, **{kind: [name]}) == ([], *listed)

    def test_a_copy_does_not_change_which_markers_are_numbering(self):
        """
        GIVEN a list whose second item starts with a name, and a later item at its place
        WHEN it is checked plain and with the name as a copy
        THEN the later item is numbering in both: the structure is read once, on the plain text
        """
        answer = "1. A\n2. Alpha 500\n3. C"

        assert find_ungrounded_numbers(answer, []) == ["500"]
        assert find_ungrounded_numbers(answer, [], copies=["2. Alpha 500"]) == []


# A copy keeps the decoration of a list marker, and a number that is not numbering is read in the
# plain scan and in the masked one alike. (answer, name, plain scan, masked scan, name list)
# fmt: off
_DATA_BESIDE_A_NAME = [
    *[pytest.param(f"Plan A 2\ndoc x\n{mark}  4. \n", f"Plan A 2\ndoc x\n{mark}",
                   ["2", "4"], ["4"], ["2"], id=f"name-ends-in-the-decoration-{name}")
      for name, mark in _DECORATION.items()],
    *[pytest.param(f"Plan A 2\ndoc x\n{mark}  4. x\n", f"Plan A 2\ndoc x\n{mark}",
                   ["2", "4"], ["4"], ["2"], id=f"name-ends-in-the-decoration-{name}-before-text")
      for name, mark in _DECORATION.items()],
    pytest.param(" -4.*_\thttp://", "_\thttp://", ["-4"], ["-4"], [], id="name-starts-in-the-decoration"),
    pytest.param(" -4.*_\thttp://", " -4.*_\thttp://", ["-4"], [], ["-4"], id="name-holds-the-marker-and-a-link"),
]
# fmt: on


class TestDataBesideACopy:
    """A number at the start of a line that is data is read by both scans, a copy or not."""

    @pytest.mark.parametrize(("answer", "name", "plain", "masked", "named"), _DATA_BESIDE_A_NAME)
    def test_both_scans_read_the_number(self, answer, name, plain, masked, named):
        """
        GIVEN an answer with a number at the start of a line that is no numbering, behind
              decoration, and a name that ends in or holds that decoration
        WHEN it is checked plain and with the name as a copy
        THEN each scan reads the numbers the table says, and the masked scan none the plain
             scan lacks
        """
        assert find_ungrounded_numbers(answer, []) == plain
        assert find_ungrounded_numbers(answer, [], copies=[name]) == masked

    @pytest.mark.parametrize(("answer", "name", "plain", "masked", "named"), _DATA_BESIDE_A_NAME)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_check_of_a_turn_keeps_the_stated_number_ungrounded(
        self, answer, name, plain, masked, named, kind
    ):
        """
        GIVEN the same answer and name, shown to the model as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN the numbers the name holds are listed as the name's, in the list of its kind, and
             the others stay ungrounded
        """
        ungrounded = [number for number in plain if number not in named]
        listed = (named, []) if kind == "project" else ([], named)

        assert _sorted_out(answer, **{kind: [name]}) == (ungrounded, *listed)
