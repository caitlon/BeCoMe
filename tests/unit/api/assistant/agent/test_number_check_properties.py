"""Property-based tests for the number check of an assistant turn (no network, no database).

``_check_numbers`` sorts the numbers of an answer into four lists: the ones no ground
supports, and the ones a copy of a project name, of an expert name or of a scale unit
explains (a unit is read as a name is, except that it may follow a number). The example tests in
``test_checks_copy_boundaries.py`` and ``test_checks_copy_drops.py`` pin single shapes; these draw
answers that mix URLs, link targets, brackets, URL schemes (whole and cut), dates, citations, list
markers (numbering and numbers that are data), Czech ordinals (alone, in runs, glued to a name) and
numbers before other words, copies of names and units, and stated numbers, and check what must hold
for every one of them. Three further classes draw lists built from CommonMark containers (ordered
and bullet lists, quotes, blank lines, lazy lines, titles), sentences with ordinals and with data
numbers, with copies of names that may cover a marker or cut an ordinal, and a number right before
a unit.
Signed numbers and ranges come in the shapes of ``test_checks_sign_shapes.py``, mixed into the
answers and alone, where their signs are checked.

The name lists of a turn are named in ``_LISTS`` and the names the answers repeat come from
``_NAME_POOL``, so a further list or a further shape of a name is a line there.
"""

import re
from dataclasses import dataclass

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from api.assistant.agent import list_numbering
from api.assistant.agent import service as service_module
from api.assistant.agent.checks import find_ungrounded_numbers, numbers_in
from tests.unit.api.assistant.agent.test_service import _ctx
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

# Each list of copies the number check knows: the context field that holds the names or units the
# model was shown, and the field of the check that holds the numbers those copies explain. The
# order is the priority: a number that several kinds hold goes to the first of them.
_LISTS = {
    "project": ("project_name_copies", "project_name"),
    "expert": ("expert_name_copies", "expert_name"),
    "unit": ("scale_unit_copies", "scale_unit"),
}

# Names as the data blocks may show them: digits, spaces, tabs and newlines, brackets, whole
# and cut URL schemes, text that reads like a citation or a part of a date, a lowercase start.
# fmt: off
_NAME_POOL = [
    "Budget 2027", "Plan 7", "Plan 1", "Plan 12", "Source 1", "doc 2", "ref 3", "2027 Plan",
    "Visit http", "Visit http:", "Visit https:", "Visit http:/", "Visit https", "//x.y/a",
    "/x.y/a", "pilot 2027", "Jana Novak", "Team A1", "Report [2", "Plan (2027)", "Plan [3]",
    "Alpha\tBeta 42", "Alpha\nBeta 42", "Zeta  9 mix", "http://x.y/page", "https://x.y/a b 5",
    "x.y/a?7", "2027-05 Plan", "17 Plan", "Q1 2027", "Dr. Alice 3", "Item 3,5", "v1.2.3 Tool",
    "Budget 2027...", "id 5 x", "Plan 1. 2", "2027 Plan 5", "2027-05-17 Plan 5", "3] Report",
    "Plan 7 http", "Plan 7 http:", "[Source 1", "Source 1, 3", "a/b 2027", "page?id=5 now",
    "see https://x.y/z", "Plan 1.", "Case 4 (v2)", "Tab\t7 Q", "Lorem 2027 Ipsum 8",
    "Plan 1. 2. 2027 x 5", "pilot 1. 2. 2027 x 7", "x.y/2027-05-17 Plan 5", "x.y/[1,3] Plan 5",
    # Full-width brackets, and line decoration at the end or start of a name.
    "Plan\u3010", "3]ref\u3010", "\u3010Plan 5\u3011", "Plan\u3010 7", "Plan A 2\ndoc x\n-",
    "Plan A 2\ndoc x\n>", "Plan A 2\ndoc x\n#", "Plan A 2\ndoc x\n*", "Plan A 2\ndoc x\n_",
    "_\thttp://x", "*_\thttp://x", "*Plan 5*", "_Plan 5_", "> Plan 5", "# Plan 5", "- Plan 5",
    "Plan 5\n-", "Plan\t5\n*\t",
    # Names that start with a word an ordinal takes, hold a run or cut one, or hold a number that
    # follows a word of the list.
    "kroku 2027", "hodnota 5", "a 12. hodnota", "12. hodnota x", "Plan 2. kroku", "st. Plan 7",
    "nejlep\u0161\u00ed 42", "st.COVID-19", "st.Plan 7",
    # Names with underscores: an emphasised number inside a name, a name between marks, an
    # underscore glued to the number or to a letter.
    "Plan _7_ beta", "__Plan 7__", "Budget _2027_", "_Plan_ 5", "Plan 5_", "x_Plan 7_y", "_Plan 7",
    "Plan __12__ x", "a _Source 1_, 3",
    # Names that end in a minus sign (U+2212, ASCII ``-`` and an en dash too), with a number of
    # their own or not, and one that starts with it: before an underscore run around a number, the
    # sign is the sign of that number. A currency sign may follow the minus.
    "Alpha \u2212", "Plan 7 \u2212", "\u2212Alpha \u2212", "Budget 2027 \u2212", "Alpha -",
    "Alpha \u2013", "Plan 7 \u2013", "Alpha -$", "Budget 2027 -$",
    # Names that end in stars, which may pair with the runs of the number after them.
    "Alpha *", "Plan 7*", "**Budget 2027**", "Beta **",
    # Units with numbers in them, which may follow a number.
    "per 1000 people", "1000 CZK", "500 CZK", "m3 per 10 km", "100 000 CZK", "per 100...",
    "1000 \u20ac", "$1000",
    # Names with the name of a currency: before a minus, and after a number.
    "Alpha K\u010d -", "Budget 5 K\u010d",
]
# Pieces a name can be made of, so that names no one listed are tried as well.
_NAME_TOKENS = [
    "Plan", "Pilot", "Source", "doc", "Budget", "x.y", "http", "https:", "//", "/", ":", "[", "]",
    "(", ")", " ", " ", " ", "1", "2", "3", "5", "7", "2027", ".", ",", "-", "\t", "\n",
    "\u3010", "\u3011", ">", "#", "*", "_", "kroku", "hodnota", "a", "12.", "kv\u011btna", "\u2013",
    "st.", "COVID-19", "\u2212", "**", '"', "$", "\u20ac", "K\u010d", "CZK",
]
_NUMBERS = ["1", "2", "3", "5", "7", "9", "12", "17", "42", "99", "2027", "1999", "7351", "100", "3.14"]
# Words that end in a digit, and the numbers written right after them. ``250 000`` holds a space, so
# it is kept out of ``_NUMBERS``: a link target with a space makes no link, and its number is read.
_DIGIT_WORDS = ["Q3", "A1"]
_LONG_NUMBERS = ["100", "250", "250 000"]
_URLS = [
    "http://x.y/page?id=5", "https://x.y/a?7", "https://x.y/z(77)", "https://x.y/z[ 7]",
    "http://x.y", "https://x.y/Budget 2027", "https://x.y/2027-05-17", "https://x.y/1.2.2027",
]
_LINKS = [
    "[x](https://x.y/z?9)", "[x](Budget 7)", "[Source 1](https://x.y/z)", "[Plan 7](p)",
    "[x](Plan(2027);2027)", "[x](https://x.y/2027-05-17)", "[x](Plan/2027-05-17)",
    "[Plan 7](p)[1]", "[5](u)", "-[7](u)", "[-3](u)", "![Plan 7](u)", "![x](7)5", "-![x](u)9",
    # Brackets and targets that make no link.
    "](7)", "](-9)", "\\[x](42)", "[x]](7)", "[x](a](99)", "`](7)`", "](https://x.y/7)", "[", "](",
]
_CITATIONS = [
    "[1]", "[2, 3]", "[Source 1, 3]", "[doc 2, 5]", "[1-3]", "\u30102\u3011", "[ref 3]",
    "[Source 1]", "[2, 3](https://x.y/z?9)",
]
_DATES = [
    "1. 2. 2027", "12. 11. 2026", "1.2.2027", "2027-05-17", "2027-5-1", "1. 2.", "3. 4. 2028",
    # Digits laid out as a date that no calendar holds.
    "1. 1. 7001", "1. 13. 2027", "32. 1. 2027", "7001-01-01", "2027-13-01",
    # No-break spaces in a date, and a time after one.
    "1.\u00a02.\u00a02027", "1. 2.\u202f2027", "2027-05-17T10:30:05+02:00", "2027-05-17T10:30-5",
]
_MARKERS = [
    # Shapes that may be a list marker, a title's number or text, as the parser reads the lines
    # around them (the pieces come in any order, so which of these a draw accepts is not fixed).
    "\n1. ", "\n2. ", "\n1) ", "\n2) ", "\n(1) ", "\n(2) ", "- ", "2. pilot ", "3. Plan ",
    "\n-  1. \n", "\n-  1. x\n", " -1.*_\t", "\n>  1. ", "\n>  1. x", "\n#  1. ", "\n*  1.* ",
    "\n_  1. ",
    "\n**1.** ", "\n**1. Plan** ", "\n## 2. Plan\n", "\n1. 2. ", "\n+ 1. ", "\n   1. ", "\n    1. ",
    "\n> 1. ", "\n- - ", "\n1.\t",
    # A number that opens no list and follows none: checked.
    "\n5000. ", "\n2027) ", "\n# 2027. ", "\n>  4. ", "\n>  4. x", "\n-  4. \n", "\n-  4. x\n",
    "\n(7) ", "\n9. Total ",
    "\n**7.** ", "\n## 8. Plan\n",
]
# Czech ordinals (alone, in runs, glued to a name that the scan takes away) and numbers before
# words that no ordinal takes: the first group is no data, the second is checked.
_ORDINAL_PIECES = [
    "Ve 2. kroku ", "5. kv\u011btna ", "12. ro\u010dn\u00edk ", "3. nejlep\u0161\u00ed ", "v 19. st. ",
    "11. a 12. hodnota ", "1., 2. a 3. krok ", "3.\u20135. m\u00edsto ", "11. a 12. v po\u0159ad\u00ed ",
    "Ve 12. st.COVID-19 ", "v 19. st.", "57. million ", "12. units ", "7. pilot ",
]
_WORDS = [
    "and", "gave", "Pilot", "v2", "is", "total", "COVID-19", "Qwen3", "a.b", "\u3010", "\u3011",
    "Q3", "A1",
]
# The underscore runs that wrap a stated number: the panel shows it in italic, in bold or in both.
_MARKS = ["_", "__", "___"]
# A signed number (``{s}`` is its minus sign) in each way a minus before it stays its sign, and
# ranges and subtractions of two numbers, which hold no sign.
_SIGNED_FORMS = [
    "**{s}{n}**", "*{s}{n}*", "***{s}{n}***", "{s}**{n}**", "{s}***{n}***", "_**{s}{n}**_",
    "**_{s}{n}_**", "*_{s}{n}_*", "_*{s}{n}*_", "{s}**_{n}_**", "{s}`{n}`", '"{s}{n}"',
    '"_{s}{n}_"', "|{s}{n}|", ">{s}{n}", "\u201c{s}{n}\u201d", "~{s}{n}", "\u20ac{s}{n}",
    "{s}[{n}](u)", "[{s}{n}](u)", "{s}[**{n}**](u)", "**[{s}{n}](u)**", "{s}![7](u){n}",
    "[=](u){s}{n}", "]({s}{n})",
    "{s}${n}", "{s}\u20ac {n}", "**{s}${n}**", "{s}**${n}**", "{s}[${n}](u)",
    "K\u010d{s}{n}", "{s}CZK {n}", "US${s}{n}",
]
_RANGE_FORMS = [
    "{n}-{m}", "**{n}**-**{m}**", "**{n}**-{m}", "{n}-**{m}**", "*{n}*-*{m}*", '"{n}"-"{m}"',
    '"{n}"-{m}', "({n})-{m}", "~~{n}~~-{m}", "{n}\\-{m}", "*({n})*-{m}", "{n}%-{m}%",
    "{n}\u20ac-{m}\u20ac", "{n} \u20ac-{m} \u20ac", "{n}--{m}", "{n}.-{m}. x", "[{n}](u)-{m}",
    "{n}-[{m}](u)", "{n}[-{m}](u)", "[{n}](u)-[{m}](u)", "{n}![x](u)-{m}", "[{n}-{m}](u)",
    "${n}-${m}", "{n}\u2013{m}", "${n}\u2013${m}", "{n} \u20ac\u2013{m} \u20ac",
    "{n} \u20ac-\u20ac{m}", "{n} K\u010d-{m} K\u010d", "{n} MW-{m} MW", "{n} EUR\u2013{m} EUR",
    "{n}CZK-{m}CZK",
]
# Forms in which only the second number is one: the first is a letter or no number at all.
_ONE_NUMBER_FORMS = ["a-{m}", "|x|-{m}", "+-{m}", "+/-{m}", "[x]({n})-{m}", "x![{n}](u)-{m}"]
# An underscore run and a comma may follow a copy too: the number after them is read.
_SEPARATORS = [" ", ";", ".", ",", "-", "", "_,", "___,"]
_MINUS_SIGNS = [
    "\u2212", "\u2212", "\u2212", "\u2212", "\u2212", "-", "\u2011", "\u2013", "\u2014", "\uff0d",
]
_GAPS = [" ", "\t", "\n", "   ", " \n "]
_GROUNDS = ["", "values: 7, 5 and 42", "totals 100 and 2027", "rows 1, 2, 3 and 12", "9 17 99"]
# Pieces written one right after another, so that dates, names and numbers run into each other.
_JOINED_PIECES = [
    "1. 2. 2027", "12. 11. 2026", "2027-05-17", "GPT-4", "gpt-4", "Q3", "v1.2.3", "COVID-19",
    "128 000", "5 000", "3,5", "2. kroku", ".", " ", ",", "-", "Change-5 000",
]
_JOINED_GROUNDS = [[], ["128000"], ["5000 and 128000"]]
# fmt: on

_MAX_EXAMPLES = 300
_SETTINGS = settings(max_examples=_MAX_EXAMPLES, deadline=None, derandomize=True)

# The pieces of a list-shaped answer, built from CommonMark containers. A list is an ordered list
# (``.`` or ``)``) at the top, in a block quote, or in the item of a bullet list, written after a
# blank line; its first item is written with 1, with a number that goes on from an earlier list at
# the same place, or with a number that is data, and its later items with 1, with their place in the
# list, with a repeat of the item before, or with a number off its place, which is data. A title is
# a bold or heading number at the start of a paragraph. A paragraph between the blocks keeps lists
# apart. The words hold no digit and start with a capital, so that no ordinal rule can hide a
# number, and the data numbers are four digits, so that none can be a chain number.
# fmt: off
_LIST_CLOSERS = [".", ")"]
_LIST_WORDS = ["Alpha", "Beta", "Budget plan", "Units", "First item", "Plan"]
_LIST_TEXT = ["A paragraph of text.", "Plan", "Budget", "More text", "Total is"]
_LIST_INDENTS = ["", " ", "  ", "   "]
_LIST_LAZY = ["A line that goes on", "Lazy text"]
_TITLE_FORMS = [
    "**{n}.** {w}", "**{n}. {w}**", "## {n}. {w}", "__{n}.__ {w}", "*{n})* {w}", "### **{n}.** {w}",
]
# A data number written as emphasis inside a block: the panel shows it bare, so the check
# reports it.
_EMPHASIS_FORMS = [
    "Total is _{n}_ CZK", "Total is __{n}__.", "(_{n}_) in all", "**_{n}_** total", "- __{n}__ x",
    "> _{n}_ x", "# __{n}__", "___{n}___ in all", "Total \u20ac_{n}_",
]
_BLOCK_SHAPES = [
    "list", "list", "list", "title", "joined", "bullets", "interleaved", "code", "emphasis",
]
_DATA_NUMBERS = ["4821", "7733", "6190", "2468", "8350", "1999"]
_LIST_NAMES = [
    "1. Budget plan", "Plan\n1", "Budget\n2", "Plan\n1. Alpha", "> 1. Plan", "**1.** Plan",
]
# fmt: on


@dataclass(frozen=True)
class _Turn:
    """One answer, the names shown to the model by list, and the grounding texts."""

    answer: str
    names: dict[str, list[str]]
    grounds: list[str]


def _norm(text: str) -> str:
    """Return a text with every run of whitespace read as one space."""
    return " ".join(text.split())


def _run(turn: _Turn) -> tuple[list[str], dict[str, list[str]]]:
    """Run the number check of a turn; return what no ground supports and the name lists."""
    ctx = _ctx()
    for kind, (copies_field, _result_field) in _LISTS.items():
        setattr(ctx, copies_field, list(turn.names.get(kind, [])))
    checked = service_module._check_numbers(turn.answer, turn.grounds, ctx)
    return checked.ungrounded, {
        kind: getattr(checked, field) for kind, (_c, field) in _LISTS.items()
    }


def _isolated_stated(answer: str) -> list[str]:
    """Return the numbers the answer states as ``; N ;`` outside every bracket.

    A number may be wrapped in underscore runs (``; _N_ ;``), which the panel shows as emphasis.
    """
    depth = 0
    inside: list[bool] = []
    for char in answer:
        if char in "([\u3010":
            depth += 1
        elif char in ")]\u3011":
            depth = max(0, depth - 1)
        inside.append(depth > 0)
    return [
        found[1]
        for found in re.finditer(r"(?<= ; )_{0,3}(\d+(?:\.\d+)?)_{0,3}(?= ; )", answer)
        if not inside[found.start()]
    ]


@st.composite
def _names(draw: st.DrawFn) -> str:
    """Draw a name: one of the pool, or one made of its pieces."""
    pooled = st.sampled_from(_NAME_POOL)
    made = st.lists(st.sampled_from(_NAME_TOKENS), min_size=2, max_size=7).map("".join)
    return draw(st.one_of(pooled, pooled, pooled, made))


def _grounds() -> st.SearchStrategy[list[str]]:
    """Draw the grounding texts: none in most draws, so that the numbers are not grounded."""
    return st.one_of(
        st.just([]), st.just([]), st.just([]), st.lists(st.sampled_from(_GROUNDS), max_size=1)
    )


@st.composite
def _turns(draw: st.DrawFn, *, copies: bool = True) -> _Turn:
    """Draw a turn: names by list, an answer that mixes pieces and copies of them, grounds.

    :param copies: False draws an answer that is not built from the names (one may still hold
        a name by chance).
    """
    shown = draw(st.lists(_names(), min_size=1, max_size=3, unique=True))
    names: dict[str, list[str]] = {kind: [] for kind in _LISTS}
    for name in shown:
        for kind in draw(st.sets(st.sampled_from(sorted(_LISTS)), min_size=1)):
            names[kind].append(name)
    plain_pieces = [
        st.sampled_from(_URLS),
        st.sampled_from(_LINKS),
        st.sampled_from(_CITATIONS),
        st.sampled_from(_DATES),
        st.sampled_from(_MARKERS),
        st.sampled_from(_ORDINAL_PIECES),
        st.sampled_from(_WORDS),
        st.builds("{} {}".format, st.sampled_from(_DIGIT_WORDS), st.sampled_from(_LONG_NUMBERS)),
        st.sampled_from(_NUMBERS).map(" ; {} ; ".format),
        st.sampled_from(_NUMBERS).map(" ; {} ; ".format),
        st.tuples(st.sampled_from(_MARKS), st.sampled_from(_NUMBERS)).map(
            lambda pair: f" ; {pair[0]}{pair[1]}{pair[0]} ; "
        ),
        st.builds(
            lambda form, sign, number: f" {form.format(s=sign, n=number)} ",
            st.sampled_from(_SIGNED_FORMS),
            st.sampled_from(_MINUS_SIGNS),
            st.sampled_from(_NUMBERS),
        ),
        st.builds(
            lambda form, n, m: f" {form.format(n=n, m=m)} ",
            st.sampled_from(_RANGE_FORMS + _ONE_NUMBER_FORMS),
            st.sampled_from(_NUMBERS),
            st.sampled_from(_NUMBERS),
        ),
    ]
    copy_piece = st.tuples(st.sampled_from(shown), st.sampled_from(_GAPS)).map(
        lambda pair: pair[0].replace(" ", pair[1])
    )
    # A number right before a copy, as a unit follows a value.
    after_a_number = st.builds(
        "{}{}{}".format,
        st.sampled_from(_NUMBERS),
        st.sampled_from([" ", "\u00a0"]),
        st.sampled_from(shown),
    )
    pieces = draw(
        st.lists(
            st.one_of(copy_piece, after_a_number, *plain_pieces)
            if copies
            else st.one_of(*plain_pieces),
            min_size=2,
            max_size=8,
        )
    )
    if copies:
        # Copies in every draw, so that the names do their work.
        for _ in range(draw(st.integers(1, 3))):
            pieces.insert(draw(st.integers(0, len(pieces))), draw(copy_piece))
    separators = draw(
        st.lists(st.sampled_from(_SEPARATORS), min_size=len(pieces) - 1, max_size=len(pieces) - 1)
    )
    answer = pieces[0] + "".join(
        sep + piece for sep, piece in zip(separators, pieces[1:], strict=True)
    )
    return _Turn(answer, names, draw(_grounds()))


@st.composite
def _substring_turns(draw: st.DrawFn) -> _Turn:
    """Draw a turn whose names are pieces cut from the answer, wherever the cut falls."""
    turn = draw(_turns(copies=False))
    names: dict[str, list[str]] = {kind: [] for kind in _LISTS}
    for _ in range(draw(st.integers(1, 3))):
        start = draw(st.integers(0, len(turn.answer) - 1))
        length = draw(st.integers(4, 18))
        for kind in draw(st.sets(st.sampled_from(sorted(_LISTS)), min_size=1)):
            names[kind].append(turn.answer[start : start + length])
    return _Turn(turn.answer, names, turn.grounds)


# The shapes of a copy that overlaps a drop. The first group holds a number outside the drop
# that the answer writes nowhere else, so the name alone holds it; the second group does not.
_HELD_FAMILIES = [
    "date-middle", "citation-middle", "url-iso", "url-dotted", "url-cite", "link-iso",
    "link-bare-iso", "url-cut-citation", "iso-eats-dotted", "iso-eats-dotted-tail",
    "list-decoration",
]  # fmt: skip
_OTHER_FAMILIES = [
    "citation", "citation-open", "citation-close", "date-after", "date-before", "date-iso",
    "scheme-end", "scheme-start", "url-ate-day", "fullwidth-bracket", "fullwidth-citation",
    "marker-tail",
]  # fmt: skip


@st.composite
def _cut_turns(draw: st.DrawFn) -> tuple[_Turn, str, tuple[str, ...]]:
    """Draw a turn with one copy that overlaps a citation, a date or a URL, or cuts a scheme.

    :return: The turn, the name, and the numbers only the name holds, outside the drop (none
        for a shape whose name holds no such number).
    """
    held, other = st.sampled_from(_HELD_FAMILIES), st.sampled_from(_OTHER_FAMILIES)
    family = draw(st.one_of(held, held, held, other))
    n = draw(st.sampled_from(["1", "2", "3", "5", "7", "9", "12"]))
    m = draw(st.sampled_from(["4", "8", "11", "42"]))
    a = draw(st.sampled_from(["1", "2"]))
    word = draw(st.sampled_from(["Plan", "Pilot", "Budget"]))
    year_part = draw(st.sampled_from(["05-17", "11-01", "12-28"]))
    only_in_name: tuple[str, ...] = ()
    if family == "citation":
        name = f"{draw(st.sampled_from(['Source', 'doc', 'ref', 'Report']))} {n}"
        core = f"[{name}, {m}]" + draw(st.sampled_from(["", "(https://x.y/z?9)", "(x)"]))
    elif family == "citation-open":
        name, core = f"Report [{n}", f"Report [{n}, {m}]"
    elif family == "citation-close":
        name, core = f"{m}] Report", f"[{n}, {m}] Report"
    elif family == "date-after":
        name, core = f"2027 {word}", f"{draw(st.sampled_from(['1', '12']))}. {n}. 2027 {word}"
    elif family == "date-before":
        name, core = f"{word} {n}", f"{word} {n}. {m}. 2027"
    elif family == "date-iso":
        name, core = f"2027-{year_part} {word}", f"x 2027-{year_part} {word} y"
    elif family == "scheme-end":
        part = draw(st.sampled_from(["http", "http:", "http:/", "https", "https:", "https:/"]))
        name = f"Visit {part}"
        rest = {"/": "/x.y", ":": "//x.y"}.get(part[-1], "://x.y")
        core = f"Visit {part}{rest}/p?id={n}"
    elif family == "scheme-start":
        part = draw(st.sampled_from(["//x.y/a", "/x.y/a"]))
        scheme = draw(st.sampled_from(["https:", "http:"]))
        name = part
        core = f"See {scheme}{part}?{n}" if part.startswith("//") else f"See {scheme}/{part}?{n}"
    elif family == "url-ate-day":
        # The URL runs to the first space and eats the day, so the date is no date.
        name, core = (
            f";1. {a}. 2027.{m}, http",
            f"http://x.y/p?id={n}Dr.;1. {a}. 2027.{m}, http://x.y/p?id={n}",
        )
    elif family == "fullwidth-bracket":
        # The citation inside the full-width brackets is read whether the name hides one of them or not.
        name, core = f"{word}\u3010", f"\u3010[{a}] {word}\u3010 x\u3011"
    elif family == "fullwidth-citation":
        name = f"{m}]ref\u3010"
        core = f"\u3010[Source {a}, {m}]ref\u3010 ; 4242 ; \u3011](. http:2027"
    elif family == "marker-tail":
        # The decoration before a list number stays, or the marker is no marker.
        name, core = draw(st.sampled_from(["_", "*_", "_*"])) + "\thttp://x", " -1.*_\thttp://x"
    elif family == "list-decoration":
        # Each of these starts a quote, a heading or a bullet, so the ``1.`` after it is numbering;
        # after an underscore it is text, which the answer would state outside the name.
        mark = draw(st.sampled_from([">", "#", "*", "-"]))
        name, core = f"Plan A {n}\ndoc x\n{mark}", f"Plan A {n}\ndoc x\n{mark}  1. x\n"
        only_in_name = (n,)
    elif family == "date-middle":
        name, core = f"{word} 1. 2. 2027 x {n}", f"see {word} 1. 2. 2027 x {n}"
        only_in_name = (n,)
    elif family == "citation-middle":
        name, core = f"{word} {m} [Source 1, 3] x {n}", f"{word} {m} [Source 1, 3] x {n}"
        only_in_name = (n,)
    elif family == "url-iso":
        name = f"x.y/2027-{year_part} {word} {n}"
        core = f"see https://x.y/2027-{year_part} {word} {n}"
        only_in_name = (n,)
    elif family == "url-dotted":
        name, core = f"x.y/1.2.2027 {word} {n}", f"see https://x.y/1.2.2027 {word} {n}"
        only_in_name = (n,)
    elif family == "url-cite":
        name, core = f"x.y/[1,3] {word} {n}", f"see https://x.y/[1,3] {word} {n}"
        only_in_name = (n,)
    elif family == "link-iso":
        name = f"x.y/2027-{year_part}) {word} {n}"
        core = f"[x](https://x.y/2027-{year_part}) {word} {n}"
        only_in_name = (n,)
    elif family == "link-bare-iso":
        name = f"{word}/2027-{year_part}) {word} {n}"
        core = f"[x]({word}/2027-{year_part}) {word} {n}"
        only_in_name = (n,)
    elif family == "url-cut-citation":
        # The URL runs to the first space, so the citation has no opening bracket left.
        name, core = f"{m}] {word} {n}", f"see https://x.y/[{a}, {m}] {word} {n}"
        only_in_name = (m, n)
    elif family == "iso-eats-dotted":
        # The ISO date goes first, so the dotted date it overlaps is no date: 3 is read.
        name = core = f"1. {m}. 2027-{year_part} {word} {n}"
        only_in_name = (m, n)
    else:
        name, core = f"2027-{year_part} {word} {n}", f"1. {m}. 2027-{year_part} {word} {n}"
        only_in_name = (n,)
    noise = draw(
        st.lists(
            st.one_of(
                st.just("now"),
                st.just("and"),
                st.sampled_from([x for x in _NUMBERS if x not in only_in_name]).map(
                    " ; {} ; ".format
                ),
            ),
            max_size=2,
        )
    )
    answer = " ".join([core, *noise])
    kind = draw(st.sampled_from(sorted(_LISTS)))
    names = {each: ([name] if each == kind else []) for each in _LISTS}
    return _Turn(answer, names, draw(_grounds())), name, only_in_name


class TestEveryNumberHasOneList:
    """A number the plain scan reports lands in exactly one list, whatever the names are."""

    @_SETTINGS
    @given(_turns())
    def test_no_number_is_lost_or_listed_twice(self, turn):
        """
        GIVEN an answer that mixes URLs, link targets, brackets, URL schemes, dates, citations
              and copies of names, with the names shown to the model split among the lists
        WHEN its numbers are checked
        THEN every number the plain scan reports is in one list, and no number is in two
        """
        ungrounded, named = _run(turn)

        lists = [ungrounded, *named.values()]
        for number in find_ungrounded_numbers(turn.answer, turn.grounds):
            assert sum(number in each for each in lists) == 1, (number, lists)
        for first, each in enumerate(lists):
            assert all(number not in other for other in lists[first + 1 :] for number in each)

    @_SETTINGS
    @given(_turns())
    def test_the_copies_add_no_number_the_plain_scan_lacks(self, turn):
        """
        GIVEN such an answer
        WHEN its numbers are checked
        THEN none of the ungrounded numbers is one the plain scan does not report
        """
        ungrounded, _named = _run(turn)

        assert set(ungrounded) <= set(find_ungrounded_numbers(turn.answer, turn.grounds))


class TestStatedNumbers:
    """A number the answer states for itself is never explained by a name."""

    @_SETTINGS
    @given(_turns())
    def test_a_number_stated_outside_every_copy_stays_ungrounded(self, turn):
        """
        GIVEN an answer with numbers stated on their own (``; 42 ;``), outside any bracket,
              and copies of names that may hold the same digits
        WHEN its numbers are checked
        THEN each stated number the plain scan reports is ungrounded, in no list of names
        """
        ungrounded, _named = _run(turn)

        plain = find_ungrounded_numbers(turn.answer, turn.grounds)
        for number in _isolated_stated(turn.answer):
            if number in plain:
                assert number in ungrounded, (number, ungrounded)

    @_SETTINGS
    @given(_turns(copies=False))
    def test_an_answer_with_no_copy_is_read_as_the_plain_scan_reads_it(self, turn):
        """
        GIVEN an answer that repeats none of the names shown to the model
        WHEN its numbers are checked
        THEN they are the plain scan's, all ungrounded, and no list of names holds one
        """
        shown = [name for names in turn.names.values() for name in names]
        if any(_norm(name.removesuffix("...")) in _norm(turn.answer) for name in shown):
            return

        ungrounded, named = _run(turn)

        assert ungrounded == find_ungrounded_numbers(turn.answer, turn.grounds)
        assert all(not numbers for numbers in named.values())


class TestCopiesThatOverlapADrop:
    """A copy that cuts a citation, a date, a URL or a URL scheme explains no more than it holds."""

    @_SETTINGS
    @given(_cut_turns())
    def test_the_copy_adds_no_number_the_plain_scan_lacks(self, drawn):
        """
        GIVEN an answer with one copy of a name that overlaps a citation or a date, sits in a
              URL or a link target, or cuts a URL scheme
        WHEN its numbers are checked
        THEN none of the ungrounded numbers is one the plain scan does not report
        """
        turn, _name, _only_in_name = drawn

        ungrounded, _named = _run(turn)

        assert set(ungrounded) <= set(find_ungrounded_numbers(turn.answer, turn.grounds))

    @_SETTINGS
    @given(_cut_turns())
    def test_a_number_only_the_name_holds_goes_to_the_list_of_its_kind(self, drawn):
        """
        GIVEN such an answer whose copy holds numbers outside the drop that the answer writes
              nowhere else, shown as a project's or an expert's name
        WHEN its numbers are checked
        THEN each of them the plain scan reports is in the list of the name's kind and not
             ungrounded
        """
        turn, _name, only_in_name = drawn

        ungrounded, named = _run(turn)

        plain = find_ungrounded_numbers(turn.answer, turn.grounds)
        (kind,) = [kind for kind, names in turn.names.items() if names]
        for number in only_in_name:
            if number in plain:
                assert number in named[kind] and number not in ungrounded, (number, named)


class TestCopiesCutFromTheAnswer:
    """A name that is a piece of the answer, cut anywhere, explains no more than it holds."""

    @_SETTINGS
    @given(_substring_turns())
    def test_the_copies_add_no_number_the_plain_scan_lacks(self, turn):
        """
        GIVEN an answer and names that are pieces of it, cut at any character, shown as
              projects' or experts' names
        WHEN its numbers are checked
        THEN none of the ungrounded numbers is one the plain scan does not report
        """
        ungrounded, _named = _run(turn)

        assert set(ungrounded) <= set(find_ungrounded_numbers(turn.answer, turn.grounds))


# What an answer may write between a copy and the number after it when the copy ends inside a word:
# an underscore run, alone or with the rest of the word, and what joins a digit tail to a word.
_WORD_RESTS = ["_", "__", "___", "_b", "__b", "_x___", "_7_", "_b2"]
_TAIL_JOINS = [",", "."]
_WORD_NAMES = [
    "Team A1", "Alpha 500", "Plan 5", "Plan v2", "Jana Novak", "x_Plan 7_y", "COVID19", "Plan 5_",
    "per 10 m3", "1000 CZK",
]  # fmt: skip
_TAIL_NUMBERS = ["9", "42", "1 234", "68,2"]


@st.composite
def _tail_turns(draw: st.DrawFn) -> tuple[str, str]:
    """Draw an answer that goes on from a copy with an underscore, a comma or a dot, and a number.

    :return: The answer and the name, which holds none of the numbers after it.
    """
    name = draw(st.sampled_from(_WORD_NAMES))
    tails = draw(
        st.lists(
            st.tuples(
                st.sampled_from(_WORD_RESTS),
                st.sampled_from(_TAIL_JOINS),
                st.sampled_from(_TAIL_NUMBERS),
            ),
            min_size=1,
            max_size=2,
        )
    )
    answer = " and ".join(name + rest + join + number for rest, join, number in tails)
    return "The " + answer + draw(st.sampled_from(["", " in all.", ". (1)"])), name


class TestACopyThatEndsInsideAWord:
    """A digit tail belongs to the word before it, whether a copy covers a part of the word."""

    @_SETTINGS
    @given(_tail_turns(), st.booleans())
    def test_the_masked_scan_reads_outside_the_copy_what_the_plain_scan_reads(self, drawn, unit):
        """
        GIVEN a copy of a name or a unit that an underscore run, or the rest of a word, and a
              comma or a dot join to a number
        WHEN the answer is checked with the copy and without it
        THEN the masked scan reports what the plain scan reports, less the numbers the name holds
        """
        answer, name = drawn

        masked = find_ungrounded_numbers(answer, [], copies=[name], units=[name] if unit else [])

        held = numbers_in([name])
        plain = find_ungrounded_numbers(answer, [])
        assert masked == [number for number in plain if number not in held], (plain, masked)


# What may be glued behind a number (superscripts, raised letters, fractions, a circled digit), and
# the names and units drawn with such numbers. No number here is one that a name holds, so a number
# the answer states is never one a copy explains.
_GLUED_BEHIND = [
    "", "\u00b9", "\u00b2", "\u207b\u2075", "\u207f", "\u1d43", "\u1d57\u02b0", "\u00bd", "\u2153",
    "\u00bc", "\u2460",
]  # fmt: skip
_GLUED_NUMBERS = ["3", "5", "9", "42", "100", "250 000"]
_GLUED_NAMES = ["Budget 2027", "Plan 7", "Team A1", "Jana Novak"]
_GLUED_UNITS = ["per 1000 people", "1000 CZK"]
_GLUED_WORDS = ["and", "total", "CZK", "m", "COVID-19", "Q3"]
# A footnote mark may stand between two pieces too.
_GLUED_SEPARATORS = [" ", "; ", ", ", "-", "", "\u00b9", "\u00b9 "]


@st.composite
def _glued_turns(draw: st.DrawFn) -> tuple[str, list[str], list[str]]:
    """Draw an answer of numbers with marks glued behind them, before names and words.

    :return: The answer, the names shown to the model and, among them, the units.
    """
    names = draw(st.lists(st.sampled_from(_GLUED_NAMES + _GLUED_UNITS), min_size=1, unique=True))
    number = st.builds(
        "{}{}".format, st.sampled_from(_GLUED_NUMBERS), st.sampled_from(_GLUED_BEHIND)
    )
    before = st.builds(
        "{}{}{}".format,
        number,
        st.sampled_from([" ", "\u00a0", ""]),
        st.sampled_from(names + _GLUED_WORDS),
    )
    pieces = draw(
        st.lists(st.one_of(number, before, st.sampled_from(names)), min_size=1, max_size=6)
    )
    answer = pieces[0]
    for piece in pieces[1:]:
        answer += draw(st.sampled_from(_GLUED_SEPARATORS)) + piece
    return answer, names, [name for name in names if name in _GLUED_UNITS]


class TestNumbersWithAGluedMark:
    """A mark glued behind a number changes nothing in how copies explain numbers."""

    @_SETTINGS
    @given(_glued_turns())
    def test_the_masked_scan_reads_outside_the_copies_what_the_plain_scan_reads(self, drawn):
        """
        GIVEN numbers with superscripts, raised letters or fractions behind them, before names,
              units and words
        WHEN the answer is checked with the names as copies and without them
        THEN the masked scan reports nothing the plain scan does not, and every number of it that no
             name holds, signed or not (a name after a number is no copy, so the number of a name
             may stay)
        """
        answer, names, units = drawn

        masked = find_ungrounded_numbers(answer, [], copies=names, units=units)

        plain = find_ungrounded_numbers(answer, [])
        assert set(masked) <= set(plain), (plain, masked)
        held = numbers_in(names)
        # The plain scan signs a number of a name after a hyphen outside a copy (``CZK-1000 CZK``).
        held |= {f"-{number}" for number in held}
        assert set(plain) - held <= set(masked), (plain, masked)


# The parts of a name that ends in a minus sign, and what an answer puts around such a name and the
# number after it. The words hold no digit, so that the only numbers are the name's own and the
# stated one.
_MINUS_WORDS = ["Alpha", "Plan", "Budget", "Pilot", "Jana Novak"]
_MINUS_OWN_NUMBERS = ["", "", "5", "7", "12", "2027"]
_MINUS_BEFORE = ["", "So ", "Total ", "\n"]
_MINUS_AFTER = ["", " in all.", ", ok", " CZK"]


@st.composite
def _minus_turns(draw: st.DrawFn, *, signed: bool) -> tuple[_Turn, str, str, str]:
    """Draw a turn whose answer repeats a name that ends in a minus sign before a marked number.

    The name is a word, a number of its own or none, and a minus sign (U+2212 in half of the
    draws, ASCII ``-`` or a dash that looks like a minus in the rest), after a space. The answer
    is optional words, the name, an underscore run, the stated number and the same run, and
    optional words.

    :param signed: True also draws a stated number that carries a sign of its own inside the run,
        and a name whose sign is glued to its last word.
    :return: The turn, the name, the sign that ends it and the stated number as written.
    """
    word = draw(st.sampled_from(_MINUS_WORDS))
    own = draw(st.sampled_from(_MINUS_OWN_NUMBERS))
    sign = draw(st.sampled_from(_MINUS_SIGNS))
    # A sign glued to a word is a hyphen, not a sign, so only the equivalence draws that shape.
    gap = draw(st.sampled_from([" ", ""])) if signed else " "
    name = " ".join(part for part in (word, own) if part) + gap + sign
    # The stated number differs from the name's own, which the name explains wherever it stands.
    number = draw(st.sampled_from([each for each in _NUMBERS if each != own]))
    if signed:
        number = draw(st.sampled_from(["", "\u2212", "-"])) + number
    mark = draw(st.sampled_from(_MARKS))
    answer = (
        draw(st.sampled_from(_MINUS_BEFORE))
        + name
        + f"{mark}{number}{mark}"
        + draw(st.sampled_from(_MINUS_AFTER))
    )
    shown = draw(st.sets(st.sampled_from(sorted(_LISTS)), min_size=1))
    names = {kind: ([name] if kind in shown else []) for kind in _LISTS}
    return _Turn(answer, names, draw(_grounds())), name, sign, number


class TestACopyEndingInAMinusSign:
    """A minus sign that ends a copy is the sign of the number after it, in both scans."""

    @_SETTINGS
    @given(_minus_turns(signed=True))
    def test_the_masked_scan_reads_outside_the_copy_what_the_plain_scan_reads(self, drawn):
        """
        GIVEN an answer that repeats a name ending in a minus sign or a dash that looks like one,
              with a number of its own or none, right before an underscore run around a number
              that may carry a sign of its own, with a grounding or none
        WHEN it is checked with the name as a copy and without it
        THEN the masked scan reports what the plain scan reports, less the numbers the name holds
        """
        turn, name, _sign, _number = drawn

        masked = find_ungrounded_numbers(
            turn.answer, turn.grounds, copies=[name], units=turn.names["unit"]
        )

        held = numbers_in([name])
        plain = find_ungrounded_numbers(turn.answer, turn.grounds)
        assert masked == [number for number in plain if number not in held], (plain, masked)

    @_SETTINGS
    @given(_minus_turns(signed=False))
    def test_a_grounded_signed_number_after_the_name_stays_grounded_in_the_service(self, drawn):
        """
        GIVEN such an answer, with the name shown to the model as a project's name, an expert's, a
              unit or several of them, and the stated number with the name's sign as the only
              grounding
        WHEN the turn's numbers are checked
        THEN nothing is ungrounded, and no list of names holds the signed number, the number the
             name holds itself being in one list of the name's kinds
        """
        turn, name, sign, number = drawn
        turn = _Turn(turn.answer, turn.names, [sign + number])

        ungrounded, named = _run(turn)

        assert ungrounded == [], (ungrounded, named)
        # A number that several kinds hold is listed with the first of them.
        listed = next(kind for kind in _LISTS if turn.names[kind])
        assert named == {
            kind: (sorted(numbers_in([name])) if kind == listed else []) for kind in _LISTS
        }, named


_AMOUNT_THEN_DASH = re.compile(r"\d\S{0,6} (?:\u20ac|K\u010d|US\$)[\u2012-\u2015]")


@st.composite
def _signed_answers(draw: st.DrawFn) -> tuple[str, list[str]]:
    """Draw an answer of signed numbers in ``_SIGNED_FORMS``, and those numbers with their signs.

    The forms stand in one sentence or in paragraphs of their own, between words that hold no digit.
    No number comes twice, so that one that keeps its sign hides none that loses it.
    """
    stated = draw(
        st.lists(
            st.tuples(
                st.sampled_from(_SIGNED_FORMS),
                st.sampled_from(_MINUS_SIGNS),
                st.sampled_from(_NUMBERS),
            ),
            min_size=1,
            max_size=3,
            unique_by=lambda item: item[2],
        )
    )
    between = draw(st.sampled_from([" and ", " ", "\n\n", ", then "]))
    answer = draw(st.sampled_from(["", "Total ", "So: "])) + between.join(
        form.format(s=sign, n=number) for form, sign, number in stated
    )
    # A range dash after a number with its currency makes a range (``5 K\u010d\u20137``).
    assume(not _AMOUNT_THEN_DASH.search(answer))
    return answer + draw(st.sampled_from(["", " CZK", " in all."])), [
        sign + number for _form, sign, number in stated
    ]


class TestSignedNumbersAndRanges:
    """A minus keeps to the number it signs in every shape, and signs no end of a range."""

    @_SETTINGS
    @given(_signed_answers())
    def test_a_signed_number_is_reported_with_its_sign(self, drawn):
        """
        GIVEN signed numbers in the shapes the panel shows with their minus, and the same numbers
              without a sign as the only grounding
        WHEN the numbers are checked
        THEN each is reported with its sign
        """
        answer, signed = drawn

        reported = find_ungrounded_numbers(answer, [" ; ".join(number[1:] for number in signed)])

        assert [number for number in signed if number not in reported] == [], reported

    @_SETTINGS
    @given(
        st.sampled_from(_RANGE_FORMS + _ONE_NUMBER_FORMS),
        st.lists(st.sampled_from(_NUMBERS), min_size=2, max_size=2, unique=True),
        st.sampled_from(["", "Total "]),
    )
    def test_a_range_reports_its_numbers_without_a_sign(self, form, numbers, before):
        """
        GIVEN a range or a subtraction of two numbers, with no grounding
        WHEN the numbers are checked
        THEN both are reported as they are written, or the second alone where the first is no
             number, and neither has a sign
        """
        n, m = numbers
        expected = [m] if form in _ONE_NUMBER_FORMS else [n, m]

        assert find_ungrounded_numbers(before + form.format(n=n, m=m), []) == expected


@dataclass(frozen=True)
class _ListTurn:
    """A turn whose answer is made of lists and titles: the numbers the panel shows as numbering
    and the numbers it shows as text."""

    turn: _Turn
    numbering: list[str]
    data: list[str]


def _goes_on(number: str, last: int | None) -> bool:
    """Tell whether a first number is numbering: 1, or the last number of its chain or one more."""
    return number == "1" or (last is not None and int(number) in (last, last + 1))


@st.composite
def _list_turns(draw: st.DrawFn) -> _ListTurn:
    """Draw an answer of lists, titles and paragraphs, and copies of names that may cover a marker.

    The numbers are sorted as the panel shows them: a list that opens at 1 or goes on from the last
    list at the same place (the same number of quotes and of items around it) has its opening number
    as numbering, any other opening number is data and moves no chain, and a later item's number is
    numbering where it is 1, its place or a repeat, and data anywhere else. A title number follows
    the same rule on a chain of its own. A line that joins a paragraph, or that is indented as code,
    is text, so its number is data.
    """
    blocks: list[str] = []
    candidates: list[str] = []
    numbering: list[str] = []
    data: list[str] = []
    chains: dict[tuple[int, bool], int] = {}
    titles: int | None = None

    def ordered_list(quoted: bool, nested: bool, indent: str) -> str:
        """Draw one ordered list at a place, and sort its numbers into the two lists."""
        key = (int(quoted), nested)
        number = _opening(
            draw, draw(st.sampled_from(["first", "goes-on", "data"])), chains.get(key)
        )
        closer = draw(st.sampled_from(_LIST_CLOSERS))
        items = draw(st.integers(1, 3))
        lines = [number]
        shown: list[str] = []
        previous_counts = _goes_on(number, chains.get(key))
        for index in range(1, items):
            # A later item is numbering where it is 1, where it equals its place (the first
            # number plus its index) or where it repeats the item before it; any other number is
            # checked, so it is data.
            kind = draw(st.sampled_from(["place", "place", "one", "repeat", "off"]))
            if kind == "repeat" and not previous_counts:
                kind = "off"
            if kind == "off":
                taken = {number, lines[-1]}
                typed = draw(st.sampled_from([n for n in _DATA_NUMBERS if n not in taken]))
                data.append(typed)
                previous_counts = False
            else:
                typed = {"place": str(int(number) + index), "one": "1", "repeat": lines[-1]}[kind]
                shown.append(typed)
                previous_counts = True
            lines.append(typed)
        if _goes_on(number, chains.get(key)):
            chains[key] = int(number) + items - 1
            numbering.append(number)
        else:
            data.append(number)
        numbering.extend(shown)
        lines = [
            f"{indent}{typed}{closer} {draw(st.sampled_from(_LIST_WORDS))}"
            + ("\n" + draw(st.sampled_from(_LIST_LAZY)) if draw(st.booleans()) else "")
            for typed in lines
        ]
        candidates.append(lines[0].splitlines()[0])
        body = "\n".join(lines)
        if quoted:
            body = "\n".join("> " + line for line in body.splitlines())
        elif nested:
            body = "- Outer item\n\n" + "\n".join("  " + line for line in body.splitlines())
        candidates.append(body)
        return body

    for _ in range(draw(st.integers(2, 6))):
        shape = draw(st.sampled_from(_BLOCK_SHAPES))
        word = draw(st.sampled_from(_LIST_WORDS))
        if shape == "emphasis":
            number = draw(st.sampled_from(_DATA_NUMBERS))
            blocks.append(draw(st.sampled_from(_EMPHASIS_FORMS)).format(n=number))
            data.append(number)
        elif shape == "bullets":
            blocks.append("- a bullet\n- another bullet")
        elif shape == "joined":
            number = draw(st.sampled_from(_DATA_NUMBERS))
            marker = draw(st.sampled_from(["{n}. {w}", "**{n}.** {w}", "{n}) {w}"]))
            blocks.append("Total is\n" + marker.format(n=number, w=word))
            data.append(number)
        elif shape == "code":
            number = draw(st.sampled_from(_DATA_NUMBERS))
            blocks.append(draw(st.sampled_from(["    ", "\t"])) + f"{number}. {word}")
            data.append(number)
        elif shape == "title":
            last = titles
            number = _opening(draw, draw(st.sampled_from(["first", "goes-on", "data"])), last)
            blocks.append(draw(st.sampled_from(_TITLE_FORMS)).format(n=number, w=word))
            candidates.append(blocks[-1])
            if _goes_on(number, last):
                titles = int(number)
                numbering.append(number)
            else:
                data.append(number)
        elif shape == "interleaved":
            # Two lists at the top with a bullet between them and no blank line: the bullet
            # ends the first list, and the second opens as any list does.
            first = ordered_list(False, False, draw(st.sampled_from(_LIST_INDENTS)))
            # Two spaces or more would make the second list the content of the bullet.
            second = ordered_list(False, False, draw(st.sampled_from(_LIST_INDENTS[:2])))
            blocks.append(first + "\n- a bullet\n" + second)
        else:
            quoted = draw(st.booleans())
            nested = not quoted and draw(st.booleans())
            indent = "" if quoted or nested else draw(st.sampled_from(_LIST_INDENTS))
            blocks.append(ordered_list(quoted, nested, indent))
    answer = ("\n\n" + draw(st.sampled_from(_LIST_TEXT)) + "\n\n").join(blocks)
    candidates += [*_LIST_NAMES, *answer.splitlines()]
    shown = draw(st.lists(st.sampled_from(candidates), min_size=1, max_size=4, unique=True))
    if answer and draw(st.booleans()):
        start = draw(st.integers(0, len(answer) - 1))
        shown.append(answer[start : start + draw(st.integers(4, 18))])
    names: dict[str, list[str]] = {kind: [] for kind in _LISTS}
    for name in shown:
        for kind in draw(st.sets(st.sampled_from(sorted(_LISTS)), min_size=1)):
            names[kind].append(name)
    return _ListTurn(_Turn(answer, names, []), numbering, data)


def _opening(draw: st.DrawFn, wanted: str, last: int | None) -> str:
    """Draw the number a list or title opens with: 1, one that goes on from ``last``, or data."""
    if wanted == "data":
        return draw(st.sampled_from(_DATA_NUMBERS))
    if wanted == "goes-on" and last is not None:
        return str(last + draw(st.integers(0, 1)))
    return "1"


class TestListShapedAnswers:
    """An answer that is a list is read the same with copies of names as without them."""

    @_SETTINGS
    @given(_list_turns())
    def test_data_is_listed_once_and_numbering_in_no_list(self, drawn):
        """
        GIVEN a list whose items count up or start again at 1, with lines that carry a number
              that is data, and copies of names that may cover a marker
        WHEN its numbers are checked
        THEN each data number is in exactly one list, and no item number is in any list
        """
        turn = drawn.turn

        ungrounded, named = _run(turn)

        lists = [ungrounded, *named.values()]
        plain = find_ungrounded_numbers(turn.answer, turn.grounds)
        for number in drawn.data:
            assert number in plain, (number, plain)
            assert sum(number in each for each in lists) == 1, (number, lists)
        for number in drawn.numbering:
            assert all(number not in each for each in lists), (number, lists)

    @_SETTINGS
    @given(_list_turns())
    def test_the_masked_scan_reads_no_number_the_plain_scan_lacks(self, drawn):
        """
        GIVEN such a list and copies of names, some of which cover a marker
        WHEN it is checked with every name as a copy, and as a turn
        THEN neither the masked scan nor the ungrounded list holds a number the plain scan
             does not report
        """
        turn = drawn.turn
        names = [name for each in turn.names.values() for name in each]

        ungrounded, _named = _run(turn)

        plain = set(find_ungrounded_numbers(turn.answer, turn.grounds))
        masked = find_ungrounded_numbers(
            turn.answer, turn.grounds, copies=names, units=turn.names["unit"]
        )
        assert set(masked) <= plain
        assert set(ungrounded) <= plain


# The sentences of an ordinal answer. An ordinal is a number from 1 to 12 before a word an ordinal
# takes, alone or in a run; a data number is one the answer writes nowhere else, from a set apart
# from 1 to 12, before a word no ordinal takes.
# fmt: off
_ORDINAL_PREFIXES = ["", "Ve ", "na ", "v ", "Podle "]
_ORDINAL_TAKERS = [
    "kroku", "místě", "ročník", "st.", "nejlepší", "hodnota", "sloupci",
]
_ORDINAL_DASH_RUN = "{a}. - {b}. {w}"
_ORDINAL_RUNS = [
    "{a}. {w}", "{a}. a {b}. {w}", "{a}., {b}. a {c}. {w}", "{a}.\u2013{b}. {w}",
    "{a}. do {b}. {w}", _ORDINAL_DASH_RUN,
]
_ORDINAL_DATA = ["57", "68", "79", "86", "93"]
_ORDINAL_DATA_WORDS = ["million", "units", "total", "pilot"]
_ORDINAL_DATA_SENTENCES = ["The value {n}. {w} here", "{n}. {w} more"]
# fmt: on


@dataclass(frozen=True)
class _OrdinalTurn:
    """A turn whose answer holds ordinals and data numbers, and the numbers of each kind."""

    turn: _Turn
    ordinals: list[str]
    data: list[str]


@st.composite
def _ordinal_turns(draw: st.DrawFn) -> _OrdinalTurn:
    """Draw sentences with ordinals and with data numbers, and names cut from them."""
    sentences: list[str] = []
    ordinals: list[str] = []
    for _ in range(draw(st.integers(1, 4))):
        a, b, c = (draw(st.integers(1, 12)) for _ in range(3))
        run = draw(st.sampled_from(_ORDINAL_RUNS))
        ordinals.extend(str(n) for n, key in ((a, "{a}"), (b, "{b}"), (c, "{c}")) if key in run)
        prefix = draw(st.sampled_from(_ORDINAL_PREFIXES))
        if run == _ORDINAL_DASH_RUN and not prefix:
            # At the start of a line ``2. - 1. kroku`` is a list item that holds a bullet that
            # holds a list, which the panel shows as three markers, not as an ordinal run.
            prefix = "Ve "
        word = draw(st.sampled_from(_ORDINAL_TAKERS))
        sentences.append(prefix + run.format(a=a, b=b, c=c, w=word))
    data = draw(st.lists(st.sampled_from(_ORDINAL_DATA), max_size=3, unique=True))
    for number in data:
        sentence = draw(st.sampled_from(_ORDINAL_DATA_SENTENCES))
        sentences.append(sentence.format(n=number, w=draw(st.sampled_from(_ORDINAL_DATA_WORDS))))
    answer = " ".join(draw(st.permutations(sentences)))
    shown: list[str] = []
    for _ in range(draw(st.integers(1, 3))):
        if draw(st.booleans()):
            shown.append(draw(st.sampled_from(sentences)))
        else:
            start = draw(st.integers(0, len(answer) - 1))
            shown.append(answer[start : start + draw(st.integers(4, 18))])
    names: dict[str, list[str]] = {kind: [] for kind in _LISTS}
    for name in shown:
        for kind in draw(st.sets(st.sampled_from(sorted(_LISTS)), min_size=1)):
            names[kind].append(name)
    return _OrdinalTurn(_Turn(answer, names, []), ordinals, data)


class TestOrdinalShapedAnswers:
    """An answer with Czech ordinals and data numbers is read the same with copies as without."""

    @_SETTINGS
    @given(_ordinal_turns())
    def test_data_is_listed_once_and_an_ordinal_in_no_list(self, drawn):
        """
        GIVEN sentences with Czech ordinals (numbers 1 to 12 before a word an ordinal takes,
              alone or in a run) and with data numbers before other words, and names that are
              pieces of the answer cut anywhere or whole sentences
        WHEN its numbers are checked
        THEN each data number is in the plain scan and in exactly one list, and no number of an
             ordinal is in any list
        """
        turn = drawn.turn

        ungrounded, named = _run(turn)

        lists = [ungrounded, *named.values()]
        plain = find_ungrounded_numbers(turn.answer, turn.grounds)
        for number in drawn.data:
            assert number in plain, (number, plain)
            assert sum(number in each for each in lists) == 1, (number, lists)
        for number in drawn.ordinals:
            assert all(number not in each for each in lists), (number, lists)

    @_SETTINGS
    @given(_ordinal_turns())
    def test_the_masked_scan_reads_no_number_the_plain_scan_lacks(self, drawn):
        """
        GIVEN such an answer and names cut from it, some of which cut an ordinal
        WHEN it is checked with every name as a copy
        THEN the masked scan holds no number the plain scan does not report
        """
        turn = drawn.turn
        names = [name for each in turn.names.values() for name in each]

        plain = set(find_ungrounded_numbers(turn.answer, turn.grounds))
        masked = find_ungrounded_numbers(
            turn.answer, turn.grounds, copies=names, units=turn.names["unit"]
        )

        assert set(masked) <= plain


# Numbers that stand before a unit, and units that open with a letter or with one to four digits.
_VALUES = [
    "7", "14", "250", "1400", "14.19", "14,19", "3.5", "1,234", "1.000.000", "1 000", "3.5.1",
    "No.3.2", "1,5,7",
]  # fmt: skip
_VALUE_GAPS = [" ", "\u00a0", "\u202f"]
_UNITS_WITH_NUMBERS = [
    "per 1000 people", "m3 per 10 km", "CZK per 5 m", "5 year plan", "12 months", "250 litres",
    "500 CZK", "1000 CZK", "100 000 CZK", "1000 \u20ac", "$500", "500 \u20ac",
]  # fmt: skip
_VALUE_BEFORE = ["", "The value is ", "It is "]
_VALUE_AFTER = ["", ".", " in all.", ", then more"]


@st.composite
def _unit_turns(draw: st.DrawFn) -> tuple[str, str]:
    """Draw an answer that writes a number, one space and a unit, and the unit.

    The number is one the unit does not hold.
    """
    unit = draw(st.sampled_from(_UNITS_WITH_NUMBERS))
    held = numbers_in([unit])
    number = draw(st.sampled_from([each for each in _VALUES if each not in held]))
    answer = (
        draw(st.sampled_from(_VALUE_BEFORE))
        + number
        + draw(st.sampled_from(_VALUE_GAPS))
        + unit
        + draw(st.sampled_from(_VALUE_AFTER))
    )
    return answer, unit


class TestAUnitAfterANumber:
    """A unit written right after a number is a copy where the plain scan reads them apart."""

    @_SETTINGS
    @given(_unit_turns())
    def test_the_masked_scan_reads_the_plain_scan_less_the_units_numbers(self, drawn):
        """
        GIVEN a number, one space and a unit, with no grounding
        WHEN it is checked with the unit as a unit copy
        THEN it reports what the plain scan reports, less the numbers the unit holds
        """
        answer, unit = drawn

        masked = find_ungrounded_numbers(answer, [], copies=[unit], units=[unit])

        held = numbers_in([unit])
        plain = find_ungrounded_numbers(answer, [])
        assert masked == [number for number in plain if number not in held], (answer, plain)

    @_SETTINGS
    @given(_unit_turns())
    def test_the_service_lists_cover_the_plain_scan(self, drawn):
        """
        GIVEN such an answer, the unit shown to the model as a unit
        WHEN the turn's numbers are checked
        THEN the plain numbers the unit holds are on the unit line, the rest ungrounded
        """
        answer, unit = drawn

        ungrounded, named = _run(_Turn(answer, {"unit": [unit]}, []))

        held = numbers_in([unit])
        plain = find_ungrounded_numbers(answer, [])
        assert sorted(ungrounded + named["unit"]) == sorted(plain), (answer, ungrounded, named)
        assert named["unit"] == [number for number in plain if number in held], (answer, named)
        assert named["project"] == named["expert"] == []


# No line starts with a number, so that a reference cannot change what is a list marker.
_REFERABLE = [
    "5", "7000", "7 000", "12\u00a0000", "7,5", "3.14", "-5", "\u22125", "3-5", "3\u22125",
    "1. 2. 2027", "**-5**", "__7000__",
]  # fmt: skip
_BETWEEN = [" ", " and ", " CZK, then ", ".\n\nTotal ", " ve 2. kroku "]
_NAMED = {"\u2212": "&minus;", "\u00a0": "&nbsp;"}


@st.composite
def _referenced_answers(draw: st.DrawFn) -> tuple[str, str]:
    """Draw an answer, and the same one with some characters of its numbers as references.

    A digit, a minus sign or a blank of a number stays as it is or is written as a decimal, a
    hexadecimal or, where HTML has one, a named reference.
    """
    plain = written = "Total "
    for index in range(draw(st.integers(1, 4))):
        between = draw(st.sampled_from(_BETWEEN)) if index else ""
        number = draw(st.sampled_from(_REFERABLE))
        plain += between + number
        written += between
        for char in number:
            forms = [char]
            if char.isdecimal() or char in "-\u2212 \u00a0":
                forms += [f"&#{ord(char)};", f"&#x{ord(char):x};", _NAMED.get(char, char)]
            written += draw(st.sampled_from(forms))
    return plain, written


class TestNumbersWrittenAsReferences:
    """The check reads a number written with references as the panel shows it."""

    @_SETTINGS
    @given(_referenced_answers(), _grounds())
    def test_references_change_no_reported_number(self, drawn, grounds):
        """
        GIVEN an answer whose digits, minus signs and blanks are written with references
        WHEN its numbers are checked
        THEN they are the numbers of the same answer in plain characters
        """
        plain, written = drawn

        assert find_ungrounded_numbers(written, grounds) == find_ungrounded_numbers(plain, grounds)


# What a number of an answer may be written as when it is a link, and what the panel shows nothing of.
_LINKED = ["{}", "[{}](u)", "[{}](7351 '42')", "[{}](<9 9>)"]
_UNSEEN = ["", "![7351](42)", "![a [42](u)](v)"]


@st.composite
def _linked_answers(draw: st.DrawFn) -> tuple[str, str]:
    """Draw an answer, and the same one with some of its numbers in links and with images."""
    plain = linked = "Total "
    for index in range(draw(st.integers(1, 4))):
        between = draw(st.sampled_from(_BETWEEN)) if index else ""
        number = draw(st.sampled_from(_REFERABLE))
        plain += between + number
        linked += between + draw(st.sampled_from(_LINKED)).format(number)
        linked += draw(st.sampled_from(_UNSEEN))
    return plain, linked


class TestNumbersInLinks:
    """The check reads the text of a link and nothing else of it, and nothing of an image."""

    @_SETTINGS
    @given(_linked_answers(), _grounds())
    def test_links_and_images_change_no_reported_number(self, drawn, grounds):
        """
        GIVEN an answer whose numbers are the text of links, with images between them
        WHEN its numbers are checked
        THEN they are the numbers of the same answer without the links and the images
        """
        plain, linked = drawn

        assert find_ungrounded_numbers(linked, grounds) == find_ungrounded_numbers(plain, grounds)


def _unsigned(number: str) -> str:
    return number.lstrip("".join(_MINUS_SIGNS))


def _assert_the_bounded_reading_holds_the_full_one(answer: str, grounds: list[str]) -> None:
    """Check an answer as it is, and as if its quotes cost too much, and compare the reports.

    :param answer: The answer, with a quote.
    :param grounds: The grounding texts.
    """
    full = find_ungrounded_numbers(answer, grounds)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(list_numbering, "_QUOTE_LINES_LIMIT", 0)
        clear_text_caches()
        bounded = find_ungrounded_numbers(answer, grounds)
    clear_text_caches()

    assert {_unsigned(number) for number in full} <= {_unsigned(number) for number in bounded}


class TestATextWithTooManyQuotes:
    """The reading of a text whose quotes cost too much leaves no number out."""

    @_SETTINGS
    @given(_turns(), st.sampled_from(["> ", ">", "\n\n    ", "1. ", "```\n"]))
    def test_it_reports_every_number_that_the_full_reading_reports(self, turn, before):
        """
        GIVEN an answer, after a quote, code or a list
        WHEN its numbers are checked as they are, and as if its quotes cost too much
        THEN the second report holds every number of the first, with its sign or without it
        """
        _assert_the_bounded_reading_holds_the_full_one(
            f"{before}{turn.answer}\n\n> x", turn.grounds
        )

    @_SETTINGS
    @given(
        st.lists(st.sampled_from(_JOINED_PIECES), min_size=2, max_size=7).map("".join),
        st.sampled_from(_JOINED_GROUNDS),
    )
    def test_it_reports_every_number_of_joined_pieces(self, joined, grounds):
        """
        GIVEN a quote of dates, names and numbers written one right after another
        WHEN its numbers are checked as they are, and as if its quotes cost too much
        THEN the second report holds every number of the first, with its sign or without it
        """
        _assert_the_bounded_reading_holds_the_full_one(f"> {joined}\n\n> x", grounds)
