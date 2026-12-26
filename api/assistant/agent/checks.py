"""Post-generation checks on an assistant answer: its citations and its numbers.

Pure text functions: no model calls and no retries. The only assistant modules they import
read the markdown of an answer; they need markdown-it-py from the `assistant` extra, so an offline
evaluation script can use them wherever that extra is installed.
"""

import logging
import re
import sys
import unicodedata
from bisect import bisect_left
from collections import deque
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, ROUND_HALF_UP, Context, Decimal
from functools import lru_cache
from itertools import groupby, islice, product
from typing import Literal, NamedTuple

from api.assistant.agent.character_references import Reference, find_references
from api.assistant.agent.inline_markup import Markup, read_paragraphs
from api.assistant.agent.list_numbering import (
    break_ranges,
    definition_labels,
    flowing_ranges,
    has_too_many_quotes,
    may_read_otherwise,
    open_html_start,
)
from api.assistant.agent.prompt import ASSISTANT_TAGS
from api.assistant.agent.reference_characters import REFERENCE
from api.utils.invisible import strip_invisible

logger = logging.getLogger(__name__)

# A bracket group: square brackets, or the full-width lenticular ones some models emit. A group
# holds no bracket of either kind: a ``[9]`` inside full-width ones is read on its own, as the chat
# panel draws it, and an unmatched ``[`` does not swallow a full-width citation after it.
_BRACKET = re.compile(r"\[([^\[\]\u3010\u3011]*)\]|\u3010([^\[\]\u3010\u3011]*)\u3011")

# The words that may label a citation, in any case: source, document, reference,
# excerpt and passage in English and Czech, and source in Russian, each with the short
# endings that make its plural and its cases. The whole word must match, so a longer
# word that only begins like one (``[reflection 3]``, ``[docker 3]``,
# ``[document-like 3]``) does not label a citation, and neither does any other word
# before a number (``[lower 6, upper 11]``, ``[Q1-Q3]``): the bracket is ordinary text.
_LABEL_WORDS = (
    r"sources?",
    r"src",
    r"docs?",
    r"documents?",
    r"refs?",
    r"references?",
    r"excerpts?",
    r"passages?",
    r"zdroj(?:e|u|y|\u016f|\u016fm|ech)?",
    r"dokument(?:y|u|\u016f)?",
    r"\u00faryv(?:ek|ky|ku|k\u016f)",
    r"pas\u00e1\u017e(?:e|\u00ed)?",
    r"\u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a"
    r"(?:\u0430|\u0443|\u043e\u043c|\u0435|\u0438|\u043e\u0432|"
    r"\u0430\u043c|\u0430\u043c\u0438|\u0430\u0445)?",
)

# The hyphen as models write it in a date, a name or a range: the plain one, U+2010 and the
# non-breaking U+2011. It stands first in a character class.
_HYPHENS = "-\u2010\u2011"
# What a citation looks like inside a bracket: integers of one to three digits separated
# by commas, semicolons, spaces, hyphens or en dashes, each with an optional label word
# in front (then an optional space, dot, colon, hash or numero sign).
_LABEL = "(?:" + "|".join(_LABEL_WORDS) + r")[\s.:#\u2116]*"
_CITATION_ITEM = rf"(?:{_LABEL})?\d{{1,3}}"
_CITATION_CONTENT = re.compile(
    rf"\s*{_CITATION_ITEM}(?:[{_HYPHENS},;\s\u2013]+{_CITATION_ITEM})*\s*", re.IGNORECASE
)
_LABEL_WORD = re.compile(_LABEL, re.IGNORECASE)
_CITED_RANGE = re.compile(rf"(\d{{1,3}})(?:\s*[{_HYPHENS}\u2013]\s*(\d{{1,3}}))?")

_FRACTIONS = "\u00bc-\u00be\u2150-\u215e\u2189"
# The characters that ``\w`` holds and that end a word or a number without being a part of it:
# superscript and subscript digits and digits in a circle (category No), and raised or lowered
# letters, which mark a footnote or a power (``7000\u00b9``, ``10\u207f``).
_NOTE_MARKS = "".join(
    char
    for char in map(chr, range(0x10000))
    if (unicodedata.category(char) == "No" and not re.match(f"[{_FRACTIONS}]", char))
    or (char.isalpha() and unicodedata.decomposition(char).startswith(("<super>", "<sub>")))
)
# The same outside the first plane, as ranges, which a character class reads fast.
_NOTE_MARKS += "\U00010780-\U000107ba\U0001f100-\U0001f10c"
# What makes a number a part of a word when it stands beside it: a letter or an underscore, or a
# letter alone. A fraction makes none, as it belongs to the number (``5\u00bd``).
_LETTER = rf"[^\W\d{_NOTE_MARKS}{_FRACTIONS}]"
_PURE_LETTER = rf"[^\W\d_{_NOTE_MARKS}{_FRACTIONS}]"
# What no word, date or name starts or ends beside: a letter, a digit, an underscore or a fraction.
_WORD_CHAR = rf"[^\W{_NOTE_MARKS}]"
# The spaces that may stand inside a number or a date, for a character class: the plain one, the
# no-break ones and those of a fixed width, such as the thin and the figure space.
_SPACES = " \u00a0\u2000-\u200a\u202f\u205f"
_SPACE = f"[{_SPACES}]"
# What is dropped from an answer before its numbers are scanned.
_BARE_URL = re.compile(r"https?://\S+")
# The decimal digits of every script, which ``\d`` matches: a date in full-width digits is a date.
_DECIMALS = re.findall(r"\d", "".join(map(chr, range(sys.maxunicode + 1))))


def _digit(low: int, high: int) -> str:
    """Give the pattern of one digit, in any script, whose value lies in a range.

    :param low: The smallest value.
    :param high: The largest value.
    :return: A character class.
    """
    return f"[{''.join(c for c in _DECIMALS if low <= unicodedata.decimal(c) <= high)}]"


# A date has a day up to 31, a month up to 12 and a year from 1000 to 2199, each looked at on its
# own (``31. 4. 2027`` is a date). Other digits laid out as one (``1. 1. 7001``, ``7001-01-01``)
# are numbers to check: the chat panel shows the first as a list inside a list whose text is 7001.
_YEAR = rf"(?:{_digit(1, 1)}\d|{_digit(2, 2)}{_digit(0, 1)})\d{{2}}"
_MONTH = rf"(?:{_digit(0, 0)}{_digit(1, 9)}|{_digit(1, 1)}{_digit(0, 2)})"
_DAY = rf"(?:{_digit(0, 0)}{_digit(1, 9)}|{_digit(1, 2)}\d|{_digit(3, 3)}{_digit(0, 1)})"
_ISO_REST = rf"[{_HYPHENS}]{_MONTH}[{_HYPHENS}]{_DAY}(?!\d)"
# The time of an ISO date goes with it: hours and minutes, with or without seconds and a zone. Any
# other text joined to the date (``T10:30.7001``, ``T10:30-5``) is read as if the date stood alone,
# and so is a time whose last digits belong to an amount (``T12:50 000``, ``T10:50 %``).
_HOUR = rf"(?:{_digit(0, 1)}\d|{_digit(2, 2)}{_digit(0, 3)})"
_SIXTY = rf"{_digit(0, 5)}\d"
_ZONE = (
    rf"(?:Z|[{_HYPHENS}\u2212+](?:{_digit(0, 0)}\d|{_digit(1, 1)}{_digit(0, 4)})(?::?{_SIXTY})?)"
)
_TIME_END = (
    rf"(?!_*[^\W_{_NOTE_MARKS}]|[{_HYPHENS}\u2212.,:+]\d"
    rf"|(?<=\d)(?:{_SPACE}?[%\u2030]|{_SPACE}\d{{3}}(?!\d)))"
)
_ISO_TIME = rf"T{_HOUR}:{_SIXTY}(?::{_SIXTY})?{_ZONE}?{_TIME_END}"
_DATE_START = rf"(?<!{_WORD_CHAR})(?<!\.)"
_DOTTED_HEAD = rf"{_DATE_START}(?:{_DAY}|{_digit(1, 9)})\.{_SPACE}?(?:{_MONTH}|{_digit(1, 9)})\."
_DATE_ISO = re.compile(rf"{_DATE_START}{_YEAR}{_ISO_REST}(?:{_ISO_TIME})?")
_DATE_DOTTED = re.compile(rf"{_DOTTED_HEAD}{_SPACE}?{_YEAR}(?!\d)")
# A dotted date as it stands when the scan reaches it: no ISO date takes its year (``2027-05-17``),
# which the scan drops first. The list reader leaves a list marker alone where such a date starts.
# A year joined to its dot (``1.2027-05-17``) is no ISO date: the scan's own lookbehind refuses it.
_DATE_AT_MARKER = re.compile(rf"{_DOTTED_HEAD}(?:{_SPACE}{_YEAR}(?!\d|{_ISO_REST})|{_YEAR}(?!\d))")
# A word, its hyphen-joined digit run, and its dot- or comma-joined digit tail (v1.2.3,
# Qwen3,5, COVID-19.5). Whether the word holds a digit and a letter, or is a capitalised
# name before a hyphen and digits, is decided in _word_drops. A word never starts right
# after a word character (12.5m2, 84.3W-1), so a number glued to a unit is left to the
# neighbour rule of _scan_numbers; a name after a dot (docs.GPT-4) is still a name. A
# hyphen-joined digit run is left out when a word character follows it (870-14cm.104),
# so that the mixed word 14cm.104 is found whole.
_WORD = re.compile(
    rf"(?<!{_WORD_CHAR})([^\W{_NOTE_MARKS}{_FRACTIONS}]+)"
    rf"([{_HYPHENS}]\d+(?!{_WORD_CHAR}))?((?:[.,]\d+)*)"
)
# What stands before the second part of a word that such marks join (``H\u2082O``), with the raised
# and lowered plus and minus of an exponent (``W\u00b7m\u207b\u00b2K``).
_WORD_AND_MARKS = re.compile(rf"{_WORD_CHAR}[{_NOTE_MARKS}\u207a\u207b\u208a\u208b]{{1,4}}\Z")
# What replaces a dropped token: neither whitespace nor a letter, so that a hyphen right
# after it does not read as a sign, and the digits around it do not run together.
_DROPPED = "\x00"
# What replaces a list marker taken out of the answer (see ``break_ranges``): a line break, so that
# a minus after it is a sign and the text never joins what stands before the marker, behind an
# invisible separator, which is no whitespace, so that a bracket group ``[5`` and ``7]`` that the
# marker splits is no citation, and numbers on both sides do not run together.
_BREAK = "\u2063\n"
# The blanks of one line: whitespace that is no line break.
_ORDINAL_BLANK = r"[^\S\r\n]+"
# The Czech words that follow an ordinal (``Ve 2. kroku``, ``5. listopadu``), a pattern each, with
# the endings of their cases. A number before one of them is an ordinal; before any other word it is
# a number to check (``57. million``). The list is closed. It holds no word that is also a common
# English one: the bare forms ``let``, ``den``, ``expert`` and ``interval`` are left out though
# Czech has them (the inflected ``experta`` and the like are no English words and stay), so that an
# English answer does not hide a value before one. It holds no quantity or unit (``bod``,
# ``milion``, ``procento`` either), so that a count written with a stray dot is checked. The
# superlative pattern takes the adjectives (nejlepsi, nejvyssiho, written here without their
# diacritics), not the adverbs (nejmene, nejvice) or the verb nejsou. A word is matched
# case-sensitively and whole.
_ORDINAL_WORDS = (
    # months, genitive
    r"ledna",
    r"\u00fanora",
    r"b\u0159ezna",
    r"dubna",
    r"kv\u011btna",
    r"\u010dervna",
    r"\u010dervence",
    r"srpna",
    r"z\u00e1\u0159\u00ed",
    r"\u0159\u00edjna",
    r"listopadu",
    r"prosince",
    # time
    r"stolet\u00edm?",
    r"tis\u00edcilet\u00edm?",
    r"l\u00e9ta",
    r"letech",
    r"rok(?:u|em)?",
    r"roce",
    r"d(?:ne|ni|nu|nem)",
    r"t\u00fdd(?:en|ne|nu|nem)",
    r"m\u011bs\u00edc(?:e|i|em)?",
    r"\u010dtvrtlet\u00edm?",
    r"pololet\u00edm?",
    r"polovin(?:a|y|\u011b|u|ou)",
    r"ro\u010dn\u00edk(?:u|em)?",
    r"kol(?:o|a|e|u|em)",
    # steps
    r"krok(?:u|em)?",
    r"f\u00e1z(?:e|i|\u00ed)",
    r"etap(?:a|y|\u011b|u|ou)",
    r"iterac(?:e|i|\u00ed)",
    # place, rank, superlative adjective
    r"m\u00edst(?:o|a|\u011b|u|em)",
    r"po\u0159ad\u00edm?",
    rf"v{_ORDINAL_BLANK}po\u0159ad\u00ed",
    r"pozic(?:e|i|\u00ed)",
    r"nej[^\W\d_]*\u0161\u00ed(?:ho|mu|m|ch|mi)?",
    # members of an ordered set
    r"hodnot(?:a|y|\u011b|u|ou)",
    r"prv(?:ek|ku|kem)",
    r"\u010dlen(?:u|em)?",
    r"kvartil(?:u|em)?",
    r"percentil(?:u|em)?",
    r"decil(?:u|em)?",
    r"kvantil(?:u|em)?",
    r"polo\u017e(?:ka|ky|ce|ku|kou)",
    r"expert(?:a|ovi|em|ka|ky|ce|ku|kou)",
    r"odborn\u00edk(?:a|ovi|em)?",
    r"n\u00e1zor(?:u|em)?",
    r"odpov\u011b(?:\u010f|di|d\u00ed)",
    r"ot\u00e1z(?:ka|ky|ce|ku|kou)",
    r"variant(?:a|y|\u011b|u|ou)",
    r"verz(?:e|i|\u00ed)",
    r"sc\u00e9n\u00e1\u0159(?:e|i|em)?",
    r"projekt(?:u|em)?",
    r"alternativ(?:a|y|\u011b|u|ou)",
    r"krit\u00e9ri(?:um|a|u|em)",
    # parts of a document or a table
    r"kapitol(?:a|y|e|u|ou)",
    r"\u010d\u00e1st(?:i|\u00ed)?",
    r"odd\u00edl(?:u|em)?",
    r"odstav(?:ec|ce|ci|cem)",
    r"\u010dl\u00e1n(?:ek|ku|kem)",
    r"stran(?:a|y|\u011b|u|ou)",
    r"sloup(?:ec|ce|ci|cem)",
    r"\u0159\u00e1d(?:ek|ku|kem)",
)
# The abbreviations that end in a dot (``st.``, ``stol.``, ``kap.``, ``odst.``, ``cl.`` with its
# diacritic) and follow an ordinal like the words. They take no look at what follows: a copy of a
# name can start right after the dot, since the character before it is no letter, so a check that
# no word character follows would let a masked copy change whether the number is an ordinal
# (``Ve 12. st.Plan 5 x`` with a name ``Plan 5``). After a letter no copy can start, so the
# words keep the check.
_ORDINAL_ABBREVIATIONS = (
    r"st\.",
    r"stol\.",
    r"kap\.",
    r"odst\.",
    r"\u010dl\.",
)
# What joins the numbers of one run (``11. a 12. hodnota``, ``1., 2. a 3. krok``,
# ``3.-5. krok`` with a dash): a conjunction between blanks, a comma with or without blanks after
# it, or a dash with or without blanks around it.
_ORDINAL_LINK = (
    rf"(?:{_ORDINAL_BLANK}(?:a|i|a\u017e|nebo|\u010di|do){_ORDINAL_BLANK}"
    rf"|,(?:{_ORDINAL_BLANK})?|(?:{_ORDINAL_BLANK})?[{_HYPHENS}\u2013](?:{_ORDINAL_BLANK})?)"
)
# An ordinal inside a sentence, as Czech writes it: one or two digits and a dot, a run of such
# numbers joined by ``_ORDINAL_LINK`` if there is one, then the blanks and one of the words or
# abbreviations. A run holds at most ten numbers, so that the scan stays linear: a long run that
# never ends in a word would be matched again from each of its numbers. In a longer run the
# numbers before the last ten are checked. No run starts at a number right after a comma with no
# blank (the lookbehind), so a longer run whose links are all such commas is checked whole.
_ORDINAL = re.compile(
    rf"(?<![\d.,])\d{{1,2}}\.(?:{_ORDINAL_LINK}\d{{1,2}}\.){{0,9}}{_ORDINAL_BLANK}"
    rf"(?:(?:{'|'.join(_ORDINAL_WORDS)})(?!\w)|(?:{'|'.join(_ORDINAL_ABBREVIATIONS)}))"
)
# The number and the dot of an ordinal, the part that is taken away.
_ORDINAL_NUMBER = re.compile(r"\d{1,2}\.")
# A markdown link's target, when it directly follows a citation (see ``strip_citations``). It stops
# at the first bracket, parenthesis or space, so that a text made of unclosed "](" never makes the
# scan run to the end of the text once per bracket.
_LINK_AFTER = re.compile(r"\([^()\[\]\s]*\)")

# How LaTeX parts the digits of one number: a thin space, or a wider one, groups thousands, and
# ``{,}`` is a comma. The panel renders no LaTeX and shows ``6\,45`` as 6,45.
_LATEX_SPACE = re.compile(r"(?<=\d)(?:\\[,;: ]|\{\\,\})(?=\d{3}(?!\d))")
_LATEX_COMMA = re.compile(r"(?<=\d)(?:\\,|\{,\})(?=\d)")
_ZERO_LED_GROUP = re.compile(r"0\d\d")
_THOUSANDS_BEHIND = re.compile(rf"(?<!\d{{4}}){_SPACE}0\d\d(?!\d)")
# The currencies that are written with letters, a closed list of spellings. ``Euro``, ``KC`` and
# ``sek`` are left out: ``Euro 6`` and ``KC-135`` are names, and ``sek`` stands for seconds.
_CURRENCY_NAMES = (
    *("K\u010d", "k\u010d", "K\u010c", "Kc", "kc", "z\u0142", "zl"),
    *("CZK", "EUR", "USD", "GBP", "PLN", "HUF", "CHF"),
    *("czk", "eur", "usd", "gbp", "pln", "huf", "chf"),
    *("SEK", "NOK", "DKK", "UAH", "RUB", "JPY", "CNY"),
)
# The name of a currency as a word of its own (``K\u010d-5``) or beside a digit (``CZK5 000``), with
# the letter of thousands or millions (``kEUR``), and a dollar with its letters (``US$5``). It is
# read as a currency sign is.
_CURRENCY_LETTERS = f"[kmt]?(?:{'|'.join(_CURRENCY_NAMES)})"
_CURRENCY_NAME = re.compile(
    rf"(?<!{_PURE_LETTER})(?:{_CURRENCY_LETTERS}(?!{_PURE_LETTER})|(?:US|CA|AU|NZ|HK|A|C|R|S)\\?\$)"
)
# The same right before and right after a digit, where no name looks like it: in any case but that of
# the seconds.
_CURRENCY_BESIDE = rf"(?![kmt]?sek)(?i:{_CURRENCY_LETTERS})"
_CURRENCY_BEFORE = re.compile(rf"(?<!{_PURE_LETTER}){_CURRENCY_BESIDE}\Z")
_CURRENCY_BEHIND = re.compile(rf"{_CURRENCY_BESIDE}(?!{_PURE_LETTER}|\d)")
_CURRENCY_AND_DIGITS = re.compile(rf"{_CURRENCY_BESIDE}\d+")
_CURRENCY_NAME_LENGTH = 4
# The marks of size written right after a number (``250k``, ``75mil.``), and the power of ten each
# stands for: a closed list, English and Czech. ``K``, ``B`` and ``m`` are left out: ``4K`` and
# ``9B`` are parts of names, and ``5m`` are metres or minutes.
_SIZES = {
    **dict.fromkeys(("k", "tis"), 3),
    **dict.fromkeys(("M", "mil", "mio", "mln", "mn"), 6),
    **dict.fromkeys(("bn", "mld", "mrd"), 9),
}
# Such a mark, also before the name of a currency (``250kEUR``), or the ``x`` of a multiple before a
# word (``7x higher``), which changes no value.
_SIZE_BEHIND = re.compile(
    rf"(?:{'|'.join(_SIZES)})(?:(?!{_WORD_CHAR})|(?={_CURRENCY_BESIDE}(?!{_PURE_LETTER}|\d)))"
    rf"|x(?=[^\S\n]+{_PURE_LETTER})"
)
# The words and abbreviations of size that may also stand one blank after a number (``75 mil.``,
# ``**75** mil.``), in any case, by the power of ten each stands for. A letter alone is none there:
# ``5 m`` is a length, and ``5 k 10`` is Czech for 5 to 10. The Czech ``bilion`` is a million
# millions.
_SIZE_ENDING = (
    r"(?:[aeiuy\u011b\u016f]|em|ech|[u\u016f]m|[i\u00ed]ch|[a\u00e1]ch|[a\u00e1]m|ami|ou)?"
)
_SIZE_WORDS = {
    3: rf"tis|tis[i\u00ed]c{_SIZE_ENDING}|thousands?",
    6: rf"mil|mio|mln|mn|mili[o\u00f3]n{_SIZE_ENDING}|millions?",
    9: rf"mld|mrd|bn|miliard{_SIZE_ENDING}|billions?",
    12: rf"bili[o\u00f3]n{_SIZE_ENDING}",
}
# The emphasis marks beside a number and its word: stars, underscores, and what an underscore run
# that is taken out leaves.
_EMPHASIS = rf"[*_{_DROPPED}]{{0,4}}"
_SIZE_WORD = re.compile(
    rf"(?:{'|'.join(f'(?P<p{power}>{words})' for power, words in _SIZE_WORDS.items())})"
    rf"(?!_*[^\W_{_NOTE_MARKS}])",
    re.IGNORECASE,
)
_SIZE_AFTER_BLANK = re.compile(
    rf"{_EMPHASIS}{_SPACE}{_EMPHASIS}{_SIZE_WORD.pattern}", re.IGNORECASE
)
# A word and a hyphen before a number with such a letter: a name (``GPT-4k``), and no range, whose
# first part starts with a digit (``250k-300k``) or with a currency (``CZK250k-300k``).
_NAME_AND_HYPHEN = re.compile(
    rf"(?<!{_WORD_CHAR})(?!{_CURRENCY_BESIDE}\d){_LETTER}{_WORD_CHAR}*[{_HYPHENS}]\Z"
)
# The units with a capital first that stand between a number and a hyphen (``5 MW-7``). A unit that
# is not here is one when the second number has it too.
_CAPITAL_UNITS = frozenset(
    {"MW", "GW", "TW", "MWh", "GWh", "TWh", "MB", "GB", "TB", "MHz", "GHz", "MPa", "GPa"}
)
# Where a number with groups of thousands may start. The digits that end a word (``Q3 250 000``)
# are no part of the number after it, unless the word is a currency (``CZK5 000``) or the next group
# starts with 0, as no number does (``x10 000``).
_GROUPS_START = (
    rf"(?=\d)(?:(?<!{_LETTER})|(?=\d{{1,3}}{_SPACE}0)|"
    + "|".join(
        rf"(?<=(?<!{_PURE_LETTER})(?i:{prefix}{name}))"
        for prefix, name in product(("", "[kmt]"), sorted(set(map(str.lower, _CURRENCY_NAMES))))
    )
    + ")"
)
_LETTER_OR_UNDERSCORE = re.compile(_LETTER)
# A word and a hyphen before a number that starts with a digit of its own and goes on with two or
# more groups. The first digits may end the word (``gpt-4 128 000``), but not before a group that
# starts with 0, as no number does (``peak-3 000 000``).
_WORD_AND_HYPHEN = re.compile(rf"({_WORD_CHAR}*{_LETTER})\d*[{_HYPHENS}]\Z")
_WORD_AND_HYPHEN_LENGTH = 24
_DIGITS_AND_GROUPS = re.compile(rf"(\d{{1,3}}){_SPACE}((?!0)\d{{3}}{_SPACE}.*)", re.DOTALL)
# The raised endings of an English ordinal (``5\u1d57\u02b0``), part of the word as those of ``5th``.
_RAISED_ORDINAL = re.compile("\u02e2\u1d57|\u207f\u1d48|\u02b3\u1d48|\u1d57\u02b0")
# What a reader takes for a minus right before a number: the hyphen-minus, the minus sign, and the
# dashes and hyphens that look like one (U+2010 to U+2015, the small, full-width, raised, modifier
# and heavy forms). What stands before it still decides whether it is one (see ``_is_signed``), so
# ``3\u20135`` stays a range. The hyphen comes first, where a character class takes it as it is.
_MINUS_SIGNS = "-\u2212\u2010\u2011\u2012\u2013\u2014\u2015\u02d7\u207b\u2796\ufe58\ufe63\uff0d"
# Those of them that write a range: the figure, en and em dash and the bar.
_RANGE_DASHES = "\u2012\u2013\u2014\u2015"
# What joins two numbers whose size is written after the second alone (``200-250k``, ``$5 to $60
# billion``): a hyphen, a dash or a minus sign with or without blanks, or a word, English or Czech,
# then the sign and the currency of the second number.
_RANGE_LINK = re.compile(
    rf"{_EMPHASIS}(?:{_SPACE}?[{_HYPHENS}{_RANGE_DASHES}\u2212]{_SPACE}?"
    rf"|{_SPACE}(?:to|and|or|a|a\u017e|do|nebo){_SPACE}){_EMPHASIS}[{_MINUS_SIGNS}]?"
    rf"(?:(?:{_CURRENCY_NAME.pattern}|\\?[$\u20ac\u00a3\u00a5]){_SPACE}?)?{_EMPHASIS}"
)
_SIGN_PREFIXES = "([{=,;:"
# What stands before a minus on the raw text decides whether it is a sign (see ``_is_signed``).
# After one of these it is not: a sentence or an ordinal ends (``3.-5. krok``), a unit ends a number
# (``5%-7%``, ``5\u00b0-7\u00b0``), a second hyphen or minus makes a dash (``5--7``), and
# ``+-5`` is a typed plus-minus sign.
_NO_SIGN_AFTER = ".!?%\u2030\u2031\u00b0\u2032+-\u2212\u2010"
# These say nothing by themselves, because they stand on both sides of a number: what is before
# them decides. The typographic quotes, the currency signs and the pictures are found by category.
_SEEN_THROUGH = "\"'|~`\\_"
_SEEN_THROUGH_CATEGORIES = frozenset({"Pi", "Pf", "So", "Sk", "Mn", "Mc", "Me"})

# What a number can run on through: the spaces, dots, commas, slashes, colons and dashes that
# join the parts of a longer number, a date or a range. A copy never starts or ends in the
# middle of such a run, so ``7 500 CZK`` is not a copy of ``500 CZK``.
_NUMBER_JOINERS = f"[{_HYPHENS}{_SPACES}.,/:\u2013\u2212]"
# A copy is a whole word sequence: no letter or digit right before or after it (an underscore
# counts as a boundary, so ``_Budget 2027_`` is a copy), no digit and joiner before it, no
# joiner and digit after it, and no percent or per-mille sign after it (``Budget 2027%``).
_WORD_BEFORE = rf"(?<![^\W_{_NOTE_MARKS}])"
_COPY_BEFORE = rf"(?<!\d{_NUMBER_JOINERS})"
# A scale unit is written right after a value (``14.19 per 1000 people``, ``14.19 1000 CZK``), so a
# copy of one may follow a digit and a space, unless one number runs over the space (see
# ``_find_copies``).
_UNIT_BEFORE = rf"(?<!\d[{_HYPHENS}.,/:\u2013\u2212])"
_COPY_AFTER = rf"(?![^\W_{_NOTE_MARKS}])(?!{_NUMBER_JOINERS}\d)(?!\s*[%\u2030])"
# A field is a name, and its digits part of the name, only when it has this many characters
# and a letter: ``Budget 2027``, ``7351 CZK``. A bare number (``2027``, ``12.5``) is never a copy.
# In a scale unit a currency sign does for the letter: ``1000 \u20ac``.
_COPY_MIN_LENGTH = 4
_CUT_MARK = "..."
# A run of a copy that neither a bare URL nor a link's target runs on through. The round and the
# square brackets, the characters ``> # * _ -`` of a line's markdown decoration and the other
# minus signs stay as they are, as the plain scan reads them: a hyphen or a minus sign that ends a
# copy is the sign of a number after it (see ``_has_minus_sign``). The ordinals stay whole where
# the plain scan drops them (see ``_drop_marks``).
_COPY_RUN = re.compile(rf"[^{_MINUS_SIGNS}\s()\[\]>#*_]+")
# The start of a bare URL; split with it, a copy gives its schemes and the parts between them.
# A scheme cut by the copy counts too: its first part at the copy's end (``http:``), its
# slashes at the copy's start (``//x.y``), so that a URL the copy cuts still reads as one.
_URL_SCHEME = re.compile(r"(https?://|\A/{1,2}|https?:?/?\Z)")
# A run of equal drop marks (see _drop_marks): what lies in a drop, or what lies outside.
_MARK_RUN = re.compile(rb"\x01+|\x00+")


def _cited_numbers(content: str) -> set[int] | None:
    """Read the integers a bracket names, if the bracket is citation-like.

    :param content: The text between the brackets.
    :return: The named integers, ranges expanded, or None when the bracket is not a
        citation (a decimal, four digits, words).
    """
    if _CITATION_CONTENT.fullmatch(content) is None:
        return None
    numbers: set[int] = set()
    for found in _CITED_RANGE.finditer(_LABEL_WORD.sub("", content)):
        first = int(found[1])
        last = int(found[2]) if found[2] is not None else first
        numbers.update(range(first, last + 1) if first <= last else (first, last))
    return numbers


def _citation_spans(text: str) -> list[tuple[int, int, set[int]]]:
    """Find every citation-like bracket group in a text.

    :param text: The text to scan.
    :return: A ``(start, end, numbers)`` triple per citation-like group, in order.
    """
    spans: list[tuple[int, int, set[int]]] = []
    for group in _BRACKET.finditer(text):
        numbers = _cited_numbers(group[1] if group[1] is not None else group[2])
        if numbers is not None:
            spans.append((group.start(), group.end(), numbers))
    return spans


def unknown_citations(answer: str, valid_numbers: set[int]) -> list[str]:
    """List the citations of an answer that name a source which was not given.

    The chat panel draws a marker only for a plain ``[n]``, so a warning about the citations
    names the brackets it means, such as ``[1, 9]``, ``[Source 9]`` or a ``[9]`` written in code.

    :param answer: The model's final answer text.
    :param valid_numbers: The source numbers handed out this turn, one-based.
    :return: Each citation, read as :func:`check_citations` reads it, that names at least one
        number not in ``valid_numbers``: as written in the answer, in order of appearance, each
        spelling once. It is empty exactly when :func:`check_citations` passes.
    """
    return list(
        dict.fromkeys(
            answer[start:end]
            for start, end, numbers in _citation_spans(answer)
            if not numbers <= valid_numbers
        )
    )


def check_citations(answer: str, valid_numbers: set[int]) -> bool:
    """Check that every citation in the answer names a source that was given.

    A citation is a bracket group such as ``[1]``, ``[1, 2]``, ``[1-3]``,
    ``[Source 1]``, ``[doc1]`` or the full-width ``\u30101\u3011``; a range names every
    number in it, and a markdown link ``[1](https://...)`` counts as the citation
    ``[1]``. A bracket holding a decimal, such as ``[11.54, 14.19]``, is not a citation.
    Every number in a bracket may carry its own label (``[Source 1, Source 2]``), but
    the label must be one of a fixed set of source words (source, doc, ref, reference,
    excerpt, passage and their Czech and Russian counterparts, in any case): any other
    word makes the bracket ordinary text, as in ``[lower 6, upper 11]``.
    Known limits: a square-bracketed group of bare integers is read as a citation, so a
    fuzzy number written ``[6, 8, 11]`` is misread; and the full-width form with a
    dagger, a number followed by a dagger and a word inside full-width brackets, as some
    models write it, is not read.
    The chat panel shows the 1 of ``[1](https://...)`` bare, so :func:`find_ungrounded_numbers`
    checks it as a number as well.

    :param answer: The model's final answer text.
    :param valid_numbers: The source numbers handed out this turn, one-based.
    :return: True when every cited number is in ``valid_numbers``; an answer with no
        citation passes, and a citation of ``0`` never does.
    """
    return cited_numbers(answer) <= valid_numbers


def cited_numbers(answer: str) -> set[int]:
    """List the source numbers an answer cites, read as :func:`check_citations` reads them.

    :param answer: The model's final answer text.
    :return: Every number named by a citation in the answer, ranges expanded.
    """
    cited: set[int] = set()
    for _start, _end, numbers in _citation_spans(answer):
        cited |= numbers
    return cited


@dataclass(frozen=True)
class _Token:
    """One number as written in a text, with every way of reading it.

    :ivar written: The token as it appears in the text, sign included.
    :ivar readings: Each reading is the list of numbers the token stands for; the token
        is grounded when all numbers of any one reading are.
    :ivar parts: The two numbers that the token is when its first digits end the word before it
        (see :func:`_parts_after_word`), or nothing.
    :ivar power: The power of ten its size stands for (see ``_SIZES`` and ``_SIZE_WORDS``): 3 for
        ``250k`` and ``250 tis.``, which are 250 or 250 000.
    """

    written: str
    readings: list[list[Decimal]]
    parts: "tuple[_Token, ...]" = ()
    power: int = 0

    @property
    def spellings(self) -> list[str]:
        """Give each number that a report may name for the token, as written."""
        return [self.written, *(part.written for part in self.parts)]


def _read_spaced(text: str) -> list[list[Decimal]]:
    """Read ``1 000`` or ``1 000,5``: one number, or a list when no group starts with 0.

    A dot decimal after the last group (``56 123.025``) is read the same way, as one
    number or as a list of two, because a table of numbers separated by spaces looks
    like a number written with space-grouped thousands.

    :param text: The matched text.
    :return: The readings.
    """
    groups = re.split(_SPACE, text)
    readings = [[Decimal(re.sub(_SPACE, "", text).replace(",", "."))]]
    if not any(group.startswith("0") for group in groups[1:]):
        readings.append([Decimal(group.replace(",", ".")) for group in groups])
    return readings


def _read_grouped(text: str) -> list[list[Decimal]]:
    """Read ``1,234.56``: comma-grouped thousands with a dot decimal.

    :param text: The matched text.
    :return: The one reading.
    """
    return [[Decimal(text.replace(",", ""))]]


def _read_dotted(text: str) -> list[list[Decimal]]:
    """Read ``1.000,50``: dot-grouped thousands with a decimal comma.

    :param text: The matched text.
    :return: The one reading.
    """
    return [[Decimal(text.replace(".", "").replace(",", "."))]]


def _read_dotgroup(text: str) -> list[list[Decimal]]:
    """Read ``1.234`` or ``12.345.678``: a decimal, or thousands, or both.

    A single dot group may be a decimal; several can only be thousands, and a thousands
    number never starts with zero.

    :param text: The matched text.
    :return: The readings.
    """
    readings: list[list[Decimal]] = []
    if not text.startswith("0"):
        readings.append([Decimal(text.replace(".", ""))])
    if text.count(".") == 1:
        readings.append([Decimal(text)])
    return readings


def _read_commas(text: str) -> list[list[Decimal]]:
    """Read comma-joined digit groups: a list, a decimal comma, or thousands.

    A later part of exactly three digits that starts with zero is a thousands group and
    never a list member; a part such as ``0.5`` is a decimal, not such a group. Parts
    with a dot decimal can only be a list.

    :param text: The matched text.
    :return: The readings.
    """
    parts = text.split(",")
    zero_led = any(_ZERO_LED_GROUP.fullmatch(part) for part in parts[1:])
    readings = [] if zero_led else [[Decimal(part) for part in parts]]
    if "." in text:
        return readings
    if len(parts) == 2:
        readings.append([Decimal(f"{parts[0]}.{parts[1]}")])
    thousands = len(parts[0]) <= 3 and all(len(part) == 3 for part in parts[1:])
    if thousands and not parts[0].startswith("0"):
        readings.append([Decimal("".join(parts))])
    return readings


def _read_fraction(text: str) -> list[list[Decimal]]:
    """Read ``5\u00bd``: a whole number and a fraction of one, side by side.

    A fraction that stands alone is no number: in the text of some PDF files the quarter sign is a
    damaged equals sign (``x \u00bc 0.26``), and as a value it would support an invented 0.25.

    A fraction that no three decimals write (a third, a sixth) is read with two.

    :param text: The matched text.
    :return: The one reading.
    """
    part = Decimal(str(unicodedata.numeric(text[-1])))
    if part != round(part, 3):
        part = round(part, 2)
    # The digits are joined and not added, because a sum is rounded to 28 of them.
    return [[Decimal(re.sub(_SPACE, "", text[:-1]) + str(part)[1:])]]


def _read_plain(text: str) -> list[list[Decimal]]:
    """Read ``14`` or ``14.19``.

    :param text: The matched text.
    :return: The one reading.
    """
    return [[Decimal(text)]]


# The forms of a number, tried in this order at each position (the first that matches
# wins): the pattern of each, and the function that reads what it matched.
_NUMBER_FORMS: dict[str, tuple[str, Callable[[str], list[list[Decimal]]]]] = {
    "fraction": (
        rf"(?:{_GROUPS_START}\d{{1,3}}(?:{_SPACE}\d{{3}})+|\d+)[{_FRACTIONS}](?!\d)",
        _read_fraction,
    ),
    "spaced": (
        rf"{_GROUPS_START}\d{{1,3}}(?:{_SPACE}\d{{3}})+(?!\d)(?:[.,]\d+)?",
        _read_spaced,
    ),
    "grouped": (
        r"\d{1,3}(?:,\d{3})+\.\d+",
        _read_grouped,
    ),
    "dotted": (
        r"[1-9]\d{0,2}(?:\.\d{3})+,\d+(?!\d|[.,]\d)",
        _read_dotted,
    ),
    "commas": (
        r"\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)+",
        _read_commas,
    ),
    "dotgroup": (
        r"\d{1,3}(?:\.\d{3})+(?!\d)",
        _read_dotgroup,
    ),
    "plain": (
        r"\d+(?:\.\d+)?",
        _read_plain,
    ),
}
_NUMBER = re.compile(
    "|".join(f"(?P<{form}>{pattern})" for form, (pattern, _) in _NUMBER_FORMS.items())
)


def _readings(form: str, text: str, negative: bool) -> list[list[Decimal]]:
    """List the ways a matched number can be read.

    :param form: Which form matched, a key of ``_NUMBER_FORMS``.
    :param text: The matched text, without a sign.
    :param negative: Whether the number carries a minus sign.
    :return: The readings, each a list of numbers.
    """
    readings = _NUMBER_FORMS[form][1](text)
    if negative:
        readings = [[reading[0].copy_negate(), *reading[1:]] for reading in readings]
    return readings


def _has_minus_sign(text: str, start: int) -> bool:
    """Tell whether a minus directly before a number is its sign.

    A minus is any of ``_MINUS_SIGNS``. It is a sign when it opens the text or follows whitespace,
    an opening bracket, an equals sign, a comma, a semicolon or a colon (``lower=-2.50``,
    ``(-5,-3)``, ``peak:-3``); in ``20-40`` it is a range. A sign after any other character
    (``"-5"``, ``**-5**``) is found on the raw text by :func:`_is_signed`, and reaches this scan
    with a line break in front of it (see :func:`_mark_cuts`).

    :param text: The scanned text.
    :param start: Index of the number's first digit.
    :return: True when the character before the digit is a sign.
    """
    if start == 0 or text[start - 1] not in _MINUS_SIGNS:
        return False
    return start == 1 or text[start - 2].isspace() or text[start - 2] in _SIGN_PREFIXES


def _is_glued(text: str, start: int) -> bool:
    """Tell whether a number is part of the word before it, which is no currency.

    :param text: The scanned text.
    :param start: Index of the number's first digit.
    :return: True for the 3 of ``Q3``, false for the 5 of ``CZK5``.
    """
    if not start or not _LETTER_OR_UNDERSCORE.match(text[start - 1]):
        return False
    return not _CURRENCY_BEFORE.search(text, max(0, start - _CURRENCY_NAME_LENGTH), start)


def _size_behind(text: str, start: int, end: int) -> str:
    """Give the mark of size right after a number, or nothing.

    :param text: The scanned text.
    :param start: Index of the number's first digit.
    :param end: Index after its last one.
    :return: ``k`` for ``250k``; nothing for ``8mm``, for a longer word and for a name (``GPT-4k``).
    """
    found = _SIZE_BEHIND.match(text, end)
    if not found or _NAME_AND_HYPHEN.search(text, max(0, start - _WORD_AND_HYPHEN_LENGTH), start):
        return ""
    return found[0]


def _size_after(text: str, start: int, end: int) -> tuple[str, int] | None:
    """Read what stands behind a number: a mark of size, a word of size or a word it is part of.

    :param text: The scanned text.
    :param start: Index of the number's first digit.
    :param end: Index after its last one.
    :return: The mark that belongs to how the number is written, and the power of ten of its size:
        ``k`` and 3 for ``250k``, nothing and 6 for ``75 mil.``, nothing and 0 for ``5 m`` and
        ``5000CZK``. None for a number that a letter behind it makes part of a word (``8mm``).
    """
    if not _LETTER_OR_UNDERSCORE.match(text, end):
        found = _SIZE_AFTER_BLANK.match(text, end)
        return "", int(str(found.lastgroup)[1:]) if found else 0
    size = _size_behind(text, start, end)
    if size or _CURRENCY_BEHIND.match(text, end):
        return size, _SIZES.get(size, 0)
    return None


def _parts_after_word(text: str, match: re.Match[str]) -> tuple[_Token, ...]:
    """Read a number whose first digits may end the word before it, as in ``gpt-4 128 000``.

    Nothing in the text tells that shape from ``peak-3 500 000``, so the number is read whole as
    well. With one group behind the digits (``peak-3 500``) it is only read whole, and so is one
    after the name of a currency or after a word that follows a number, which may be its unit
    (``5 mil-7 500 000``).

    :param text: The scanned text.
    :param match: The number, a match of ``_NUMBER``.
    :return: The digits after the hyphen and the number behind them, or nothing.
    """
    number = _DIGITS_AND_GROUPS.fullmatch(match[0])
    if not number:
        return ()
    start = match.start()
    word = _WORD_AND_HYPHEN.search(text, max(0, start - _WORD_AND_HYPHEN_LENGTH), start)
    if not word or _CURRENCY_BEFORE.search(text, word.start(), word.end(1)):
        return ()
    if _AMOUNT_BEFORE.search(text, max(0, word.start() - _AMOUNT_LENGTH), word.start()):
        return ()
    return tuple(_scan_numbers("\n".join(number.groups())))


def _scan_numbers(text: str) -> list[_Token]:
    """Find the numbers in a text.

    A token next to a letter or an underscore (``Qwen3``, ``1st``, ``H2O``), unless the letter
    belongs to the name of a currency (``CZK5 000``, ``5000CZK``) or is a mark of size
    (``250k``, see ``_SIZES``), is not a number. The answer reaches this scan with the underscores that the chat panel takes for
    emphasis marks already taken out (see :func:`_underscore_marks`), so the underscore that is
    left next to a number is one that cannot be one: ``a_1``, ``x_2027``, ``foo_7000_bar``. The
    number after such a word and a space is one of its own (``Q3 250 000``, see
    ``_GROUPS_START``), and may be one after a word with a hyphen and digits (``gpt-4 128 000``,
    see :func:`_parts_after_word`).

    A word of size one blank after a number gives it a further value, and is no part of how it is
    written (see ``_SIZE_WORDS``). The first number of a range without a size of its own shares the
    one of the second (``200-250k``, see ``_RANGE_LINK``).

    A superscript or subscript digit, a fraction, a digit in a circle and a raised or lowered
    letter are no such letters (``100\u00b2`` is 100, see ``_NOTE_MARKS``), but a raised
    ordinal ending is part of the word (``5\u1d57\u02b0``). A fraction right after a whole number
    belongs to it (see :func:`_read_fraction`), and one that stands alone is no number.

    :param text: The text to scan.
    :return: The number tokens, in reading order.
    """
    text = _LATEX_COMMA.sub(",", _LATEX_SPACE.sub(" ", text))
    tokens: list[_Token] = []
    last = 0
    for match in _NUMBER.finditer(text):
        start, end = match.span()
        if _is_glued(text, start):
            continue
        after = _size_after(text, start, end)
        if after is None or _RAISED_ORDINAL.match(text, end):
            continue
        size, power = after
        negative = _has_minus_sign(text, start)
        form = str(match.lastgroup)
        if power and tokens and _RANGE_LINK.fullmatch(text, last, start):
            tokens[-1] = replace(tokens[-1], power=power)
        last = end
        tokens.append(
            _Token(
                written=text[start - negative : end] + size,
                readings=_readings(form, match[0], negative),
                parts=_parts_after_word(text, match),
                power=power,
            )
        )
    return tokens


# What stands for a decoded character where the written text is looked at: no blank, no bracket, no
# digit and no letter.
_FROM_REFERENCE = "\ufffc"


_Links = Literal["none", "hidden", "doubted"]


@dataclass(frozen=True)
class _Reading:
    """A text as the panel shows its character references, with the way back to how it is written.

    Emphasis, list markers, citations, links and addresses are markup, which is read from the
    written text, so a decoded character is never a part of one: ``&#91;42&#93;`` is shown as [42],
    and the 42 is a number to check. Everything else, a name, a sign, a number, is read as it is
    shown.

    :ivar written: The text with its references.
    :ivar text: The text with each reference replaced by what it is shown as. A character that
        renders as nothing leaves nothing.
    :ivar index: For each character of ``text``, the position it came from in ``written``.
    :ivar decoded: One byte per character of ``text``: 1 when it comes from a reference, 2 when it
        stands right after a reference that is shown as nothing, else 0.
    :ivar every: Whether the references that are shown as they are written are decoded too.
    :ivar links: How its links are read (see :func:`_how_links_read`).
    :ivar cites: Whether a bracket of numbers is a citation, whose numbers are no values.
    """

    written: str
    text: str
    index: list[int]
    decoded: bytes
    every: bool
    links: _Links
    cites: bool

    def at(self, position: int) -> int:
        """Find the character of ``text`` that comes from a position of ``written``, or the next."""
        return bisect_left(self.index, position)

    def runs(self, pattern: re.Pattern[str]) -> Iterator[tuple[int, int]]:
        """Find the runs of a mark in ``text``, each written in one piece.

        A run ends where a decoded mark meets a written one, and where a reference shown as nothing
        parts two written ones, because the panel reads the written marks as they are written.

        :param pattern: Matches a run of one mark.
        :return: The ``(start, end)`` range of each run, in order.
        """
        for found in pattern.finditer(self.text):
            start = found.start()
            for at in range(start + 1, found.end()):
                was_decoded, is_decoded = self.decoded[at - 1] == 1, self.decoded[at] == 1
                adjoins = is_decoded or self.index[at] == self.index[at - 1] + 1
                if was_decoded != is_decoded or not adjoins:
                    yield start, at
                    start = at
            yield start, found.end()

    def as_written(self, text: str, index: list[int], *, blanks: bool = False) -> str:
        """Hide the decoded characters of a text derived from ``text``.

        :param text: The derived text.
        :param index: For each of its characters, the position it came from in ``self.text``.
        :param blanks: Whether a decoded blank stays one, as it ends a bare address.
        :return: A text of the same length with ``_FROM_REFERENCE`` for each decoded character. What
            stands right after a reference shown as nothing does not touch what is before it, so a
            bracket there becomes a blank, unless it opens a citation. An address may start there,
            and a blank stays one.
        """
        if not any(self.decoded):
            return text
        hidden = list(text)
        for place, (char, i) in enumerate(zip(text, index, strict=True)):
            if not self.decoded[i] or char != self.text[i]:
                continue
            if char.isspace() and (blanks or self.decoded[i] == 2):
                continue
            hidden[place] = _FROM_REFERENCE if self.decoded[i] == 1 else self._after_nothing(i)
        return "".join(hidden)

    def _after_nothing(self, i: int) -> str:
        """Give what stands for a written character that follows a reference shown as nothing."""
        char = self.text[i]
        if char in "[\u3010" or self.text.startswith(("http://", "https://"), i):
            return char
        return " " if char in "()]\u3011" else _FROM_REFERENCE


def _how_links_read(text: str, second: bool) -> _Links:
    """Tell how the links of a text are read.

    markdown-it, which finds the paragraphs here, and the panel's parser take a few odd shapes for
    different blocks, and what is a link for one may be text for the other. A text that may hold
    such a shape is read a second time, each line on its own, code and HTML included, and with
    nothing of a link hidden but its opening bracket, so that a number is found whichever of the
    two is right.

    :param text: The text, with the invisible characters already removed.
    :param second: Whether this is the second reading.
    :return: ``none`` for a text without a target and without a definition.
    """
    if "](" not in text and "]:" not in text:
        return "none"
    return "doubted" if second and may_read_otherwise(text) else "hidden"


@lru_cache(maxsize=32)
def _decode(text: str, every: bool = False, cites: bool = True) -> _Reading:
    """Decode the character references of a text that the panel decodes, each once.

    :param text: The text, with the invisible characters already removed.
    :param every: Whether to decode the references too that are shown as they are written.
    :param cites: Whether a bracket of numbers in the text is a citation.
    :return: The text as it is shown (see :func:`find_references` for which references are).
    """
    pieces: list[str] = []
    index: list[int] = []
    decoded = bytearray()
    position = 0
    after_nothing = False
    references = find_references(text, every=every)
    for start, end, characters in [*references, Reference(len(text), len(text), "")]:
        shown = strip_invisible(characters)
        plain = bytearray(start - position)
        if after_nothing and plain:
            plain[0] = 2
        pieces += [text[position:start], shown]
        index += [*range(position, start), *[start] * len(shown)]
        decoded += plain + b"\x01" * len(shown)
        after_nothing = not shown
        position = end
    links = _how_links_read(text, every)
    return _Reading(text, "".join(pieces), index, bytes(decoded), every, links, cites)


_UNDERSCORE_RUN = re.compile(r"_+")
_ENDS_NUMBER = re.compile(rf"[\d{_FRACTIONS}]")
_EMPHASIS_MARKS = re.compile(r"[*_]+")
# The end of the label of a definition, and what stands for it when the text is read as if it defined
# nothing.
_COLONS = ("]:", "];")
# An amount that a currency sign after it belongs to: a digit, the ``,-`` of a whole price, what
# closes around it, a word for thousands, millions or billions, and blanks.
_CLOSERS = "*_`\"'\u201c\u201d\u00bb)]"
_CLOSING = rf"[{re.escape(_CLOSERS)}]{{0,6}}"
_LARGE = (
    r"(?:tis|tis[i\u00ed]c\w{0,3}|ml[nd]|mrd|mio|mil|mn|m?bn|[km]|thousands?"
    r"|(?:mil|bil)l?i[o\u00f3]n\w{0,3}|miliard\w{0,3})\.?"
)
_AMOUNT_END = rf"(?:,[{_HYPHENS}\u2013\u2014])?{_CLOSING}(?:[^\S\n]{{0,3}}{_LARGE}{_CLOSING})?"
_AMOUNT_BEFORE = re.compile(rf"[\d{_FRACTIONS}]{_AMOUNT_END}[^\S\n]{{1,8}}\Z", re.IGNORECASE)
_AMOUNT_LENGTH = 48
_MINUS = re.compile(rf"[{_MINUS_SIGNS}]")
# What may stand between a minus and its digit, besides the hidden parts of a link.
_SIGN_MARKS = "*_`"
# A minus sign, then any number of underscores, then a digit: what may follow a run that opens
# a signed number (``_-5``, ``__-_5``).
_SIGN_THEN_DIGIT = re.compile(rf"[{_MINUS_SIGNS}]_*\d")
# What an amount is read without: the emphasis marks, the backticks and the backslashes.
_HIDDEN_MARKS = _SIGN_MARKS + "\\"
# What marks a character that lies in a bare URL or in a hidden part of a link (see
# ``_address_mask``).
_BARE, _HIDDEN = 1, 2
# The classes of the character before or after a run: none of the two, whitespace, punctuation.
_OTHER, _WHITESPACE, _PUNCTUATION = 0, 1, 2


def _flank_class(char: str) -> int:
    """Classify a character as micromark does when it decides whether an emphasis run can open.

    Whitespace is what ``str.isspace`` says, which is what micromark takes for whitespace (the
    JavaScript class) in every character that can reach this point: ``strip_invisible`` has
    already turned the control characters U+001C to U+001F and U+0085 into spaces, which are
    whitespace for Python only, and has removed U+FEFF and the null character, whitespace for
    micromark only. Punctuation is any character of the Unicode categories P and S, which holds
    every ASCII punctuation mark. Anything else is a letter, digit or other character. The panel's
    parser reads UTF-16 code units, so a character outside the Basic Multilingual Plane is two
    surrogate halves, which are neither: it is a letter, an emoji included. A character that
    Python's tables do not know (category Cn) counts as punctuation, the choice that can only
    add marks, since a browser may know a newer one.

    :param char: One character of a text from ``strip_invisible``.
    :return: ``_WHITESPACE``, ``_PUNCTUATION`` or ``_OTHER``.
    """
    if char.isspace():
        return _WHITESPACE
    if ord(char) > 0xFFFF:
        return _OTHER
    category = unicodedata.category(char)
    return _PUNCTUATION if category[0] in "PS" or category == "Cn" else _OTHER


def _flanks(text: str, start: int, end: int) -> tuple[bool, bool]:
    """Tell whether an emphasis run can open emphasis and whether it can close it.

    A star run can open when it is left-flanking (the next character is no whitespace, and is no
    punctuation unless the one before is whitespace or punctuation), and can close when it is
    right-flanking, by the mirror rule. An underscore run can open only when, besides, it is not
    right-flanking or the one before is punctuation, and close by the mirror of that. The start
    and the end of the text are whitespace.

    :param text: The text, with the invisible characters already removed.
    :param start: Index of the run's first character, a star or an underscore.
    :param end: Index after the run's last character.
    :return: ``(can_open, can_close)``.
    """
    before = _flank_class(text[start - 1]) if start else _WHITESPACE
    after = _flank_class(text[end]) if end < len(text) else _WHITESPACE
    opens = not after or (after == _PUNCTUATION and before)
    closes = not before or (before == _PUNCTUATION and after)
    if text[start] == "*":
        return bool(opens), bool(closes)
    return bool(opens and (before or not closes)), bool(closes and (after or not opens))


def _underscore_marks(text: str, every: bool = False) -> list[tuple[int, int]]:
    """Find the underscore runs next to a number that could open or close emphasis in the panel.

    The panel shows ``__7000__`` as bold 7000 and ``_7000_`` as italic 7000, with no underscore,
    but the scan skips a number next to an underscore. A run is read as markup when CommonMark's
    flanking rules let it open or close, whether or not another run pairs with it: a digit right
    after a run that can open (or a minus sign, any underscores and then a digit, so that
    ``_-5_`` and ``__-_5_`` keep their sign), or a digit right before a run that can close, makes
    the whole run markup. No parser runs and nothing pairs: the reading looks at the two
    characters beside each run, so it is linear and holds for any text.

    A run can open or close by CommonMark's rules (see :func:`_flanks`). A run inside a word
    (``a_1``, ``x_2027``, ``foo_7000_bar``) can do neither and is no mark, so an identifier
    keeps the underscore that glues its digits. An underscore outside a word next to a number
    (``_7000``, ``7000_``) is read as a mark though the panel may show it as it is. The reading
    never leaves a number glued to an underscore the panel hides, and taking a run out never
    joins text or makes a sign, apart from a run between a sign and its digit (see
    :func:`_mark_cuts`). A number the panel shows across a
    mark is read in pieces: ``x 3._93_`` shows 3.93 and reads 3 and 93.

    The characters beside a run decide as they are written, where a reference begins with ``&`` and
    ends with ``;``, and the digit beside it counts as it is shown, so ``_&#55;000_`` is 7000. An
    underscore that is itself decoded is shown, and is read as any other that is.

    :param text: The answer, with the invisible characters already removed.
    :param every: Whether to decode the references too that are shown as they are written.
    :return: The ``(start, end)`` range of each run to take out, in order and apart, in the text
        that :func:`_decode` gives.
    """
    read = _decode(text, every)
    text = read.text
    marks: list[tuple[int, int]] = []
    for start, end in read.runs(_UNDERSCORE_RUN):
        if read.decoded[start] == 1:
            can_open, can_close = _flanks(text, start, end)
        else:
            can_open, can_close = _flanks(read.written, read.index[start], read.index[end - 1] + 1)
        number_after = text[end : end + 1].isdecimal() or _SIGN_THEN_DIGIT.match(text, end)
        if (can_open and number_after) or (
            can_close and start and _ENDS_NUMBER.match(text, start - 1)
        ):
            marks.append((start, end))
    return marks


def _link_parts(read: _Reading) -> dict[int, tuple[int, bool]]:
    """Find what the panel does not show of the links and images of a text.

    A link shows its text alone, so its opening bracket is hidden, and so is all from its closing
    bracket to the end of its target or label. An image shows nothing. Everything else that looks
    like a target, such as the ``](7000)`` that no bracket opens, is text.

    :param read: The text (see :func:`_decode`).
    :return: By where each part starts, in order and apart: its end, and whether it is the opening
        bracket of a link. All are places in the shown text. A text the parser cannot read has none,
        and the second reading of a doubtful one has only the opening brackets.
    """
    if read.links == "none":
        return {}
    try:
        paragraphs = read_paragraphs(read.written, read.links == "doubted").markup
    except ValueError:  # a lone surrogate, which ``_list_breaks`` logs
        return {}
    spans: list[tuple[int, int, bool]] = []
    for kind, start, end, text_end in (piece for markup in paragraphs for piece in markup):
        if kind == "link":
            spans.append((start, start + 1, True))
        if kind in ("link", "image") and read.links == "hidden":
            spans.append((start if kind == "image" else text_end, end, False))
    parts: dict[int, tuple[int, bool]] = {}
    position = 0
    for start, end, opens in sorted(spans):
        if start >= position:  # not inside an image
            parts[read.at(start)] = (read.at(end), opens)
            position = end
    return parts


def _address_mask(read: _Reading, parts: dict[int, tuple[int, bool]]) -> bytearray:
    """Mark the characters of a shown text that lie in a hidden part of a link or in a bare URL.

    The bare URLs are found in the text with the hidden parts replaced by ``]`` of the same length,
    so that a URL that starts inside a target is no URL and the positions stay those of ``text``.

    :param read: The text (see :func:`_decode`).
    :param parts: The hidden parts (see :func:`_link_parts`).
    :return: One byte per character of the shown text: ``_HIDDEN`` inside a hidden part, ``_BARE``
        inside a bare URL, else 0.
    """
    text = read.text
    addresses = bytearray(len(text))
    left = list(read.as_written(text, list(range(len(text))), blanks=True))
    for start, (end, _opens) in parts.items():
        left[start:end] = "]" * (end - start)
    for found in _BARE_URL.finditer("".join(left)):
        addresses[found.start() : found.end()] = bytes([_BARE]) * len(found[0])
    for start, (end, _opens) in parts.items():
        addresses[start:end] = bytes([_HIDDEN]) * (end - start)
    return addresses


@dataclass
class _OpenRun:
    """An emphasis run that can open emphasis and still has marks that no closing run took.

    :ivar mark: ``*`` or ``_``.
    :ivar size: How many of its marks are left.
    :ivar can_close: Whether the run could close emphasis as well.
    """

    mark: str
    size: int
    can_close: bool


@lru_cache(maxsize=32)
def _emphasis_runs(text: str, every: bool) -> dict[int, tuple[int, bool]]:
    """Find the runs and hidden parts of links that a minus may follow, and whether it is a sign.

    It is after a run that opens emphasis or could open it, and after a star that is shown. It is
    left to what stands before the run when the run closes emphasis with all its marks, and when it
    is an underscore that can open nothing (``x_-5``).

    ``**3**-5`` is shown as 3-5 and ``2**-5`` as it is written, though the run before the minus has
    the same neighbours in both, so the runs are paired by CommonMark's rules, inside each
    paragraph or heading that markdown-it finds. The pairing decides the sign of a number and
    nothing else, so it is made only for a text with a run, a link or a ``>`` before such a minus.
    What the panel hides of a link or an image leaves the sign to what stands before it. A text the
    parser cannot read has no runs, and a star before a minus then makes a sign.

    :param text: The text, with the invisible characters already removed.
    :param every: Whether to decode the references too that are shown as they are written.
    :return: The start of each run and hidden part, and whether it makes a minus a sign, by its end,
        in the text that :func:`_decode` gives.
    """
    read = _decode(text, every)
    try:
        unmarked, paragraphs = read_paragraphs(text, read.links == "doubted")
    except ValueError:  # a lone surrogate, which ``_list_breaks`` logs
        return {}
    return {
        read.at(end): (read.at(start), makes_sign)
        for markup in paragraphs
        for end, (start, makes_sign) in _block_runs(unmarked, markup)
    }


def _block_runs(text: str, markup: Iterable[Markup]) -> Iterator[tuple[int, tuple[int, bool]]]:
    """Read the emphasis runs of one paragraph or heading.

    A run in the text of a link pairs inside it only, and the runs around the link pair across it.
    The brackets and the target of a link, an image and the brackets of an autolink are not shown,
    so what is before a minus that follows one is the last character that is.

    :param text: The text, with blanks for its quote and list marks.
    :param markup: The markup of the paragraph (see :func:`read_paragraphs`).
    :return: The end of each run, with its start and whether it makes a minus after it a sign. An
        end that is not shown counts as a run that leaves the sign to what is before it.
    """
    runs: list[tuple[int, int]] = []
    for piece in markup:
        if piece.kind == "run":
            runs.append((piece.start, piece.end))
        elif piece.kind == "autolink":
            yield piece.end, (piece.end - 1, False)
        elif piece.kind in ("link", "image"):
            first = bisect_left(runs, (piece.start, 0))
            yield from _paired_runs(text, runs[first:])
            del runs[first:]
            if piece.kind == "link":
                yield piece.start + 1, (piece.start, False)
            yield piece.end, (piece.start if piece.kind == "image" else piece.text_end, False)
    yield from _paired_runs(text, runs)


def _paired_runs(text: str, runs: list[tuple[int, int]]) -> Iterator[tuple[int, tuple[int, bool]]]:
    """Pair emphasis runs, and tell of each whether a minus right after it is a sign.

    :param text: The text.
    :param runs: The start and the end of each run, in order.
    :return: The end of each run, with its start and whether it makes a minus after it a sign.
    """
    opened: list[_OpenRun] = []
    searched: dict[tuple[str, bool, int], int] = {}
    for start, end in runs:
        mark = text[start]
        can_open, can_close = _flanks(text, start, end)
        left = end - start
        if can_close:
            left = _close_run(opened, searched, mark, left, can_open)
        yield end, (start, bool(left) and (can_open or mark == "*"))
        if left and can_open:
            opened.append(_OpenRun(mark, left, can_close))


def _close_run(
    opened: list[_OpenRun],
    searched: dict[tuple[str, bool, int], int],
    mark: str,
    size: int,
    can_open: bool,
) -> int:
    """Pair an emphasis run that can close with the open runs before it, the nearest first.

    Two runs of one mark pair unless one of them can both open and close, their lengths add up to
    a multiple of three and the closing one's is none (CommonMark's rule of three).

    :param opened: The open runs, which lose the marks that pair and the runs passed over.
    :param searched: For each kind of closing run, how many of the open runs are known not to pair
        with it, so that no run is tried twice and the reading stays linear.
    :param mark: ``*`` or ``_``.
    :param size: The number of marks in the run.
    :param can_open: Whether the run can open emphasis as well.
    :return: How many of its marks found no partner.
    """
    while size:
        kind = (mark, can_open, size % 3)
        for place in range(len(opened) - 1, min(searched.get(kind, 0), len(opened)) - 1, -1):
            run = opened[place]
            apart = (can_open or run.can_close) and size % 3 and not (run.size + size) % 3
            if run.mark == mark and not apart:
                break
        else:
            searched[kind] = len(opened)
            return size
        used = 2 if run.size > 1 and size > 1 else 1
        run.size -= used
        size -= used
        del opened[place + (run.size > 0) :]
        for other, known in searched.items():
            searched[other] = min(known, place)
    return size


def _is_currency(shown: str) -> bool:
    """Tell whether a piece that :func:`_shown_before` gives is a currency sign or name."""
    return len(shown) > 1 or (bool(shown) and unicodedata.category(shown) == "Sc")


def _sign_after(char: str) -> bool | None:
    """Tell whether a minus right after a character is a sign, as far as the character says.

    :param char: The character before the minus.
    :return: False after what ends a number or a word (a letter, a digit, a closing bracket and
        ``_NO_SIGN_AFTER``), None for a character that is seen through (``_SEEN_THROUGH``), and
        True after anything else: whitespace, an opening bracket, a separator, an operator. A sign
        made of others (``\u2103``, ``\u33a1``, a full-width ``%``) counts as the last of them.
    """
    if _is_currency(char):
        return None
    char = unicodedata.normalize("NFKC", char)[-1]
    if char in _NO_SIGN_AFTER:
        return False
    if char == "^" or char.isspace():
        return True
    if char in _SEEN_THROUGH:
        return None
    category = unicodedata.category(char)
    if category in _SEEN_THROUGH_CATEGORIES:
        return None
    return not (category[0] in "LN" or category == "Pe")


class _Signed(NamedTuple):
    """The number after a minus that may be its sign.

    :ivar minus: The minus.
    :ivar digit: Index of its first digit.
    :ivar currency: The currency sign between the two, or nothing.
    :ivar blank: Whether a blank follows that currency sign.
    :ivar shown: The amount from its digit on, without marks and links (see :func:`_amount_text`).
    """

    minus: str
    digit: int
    currency: str
    blank: bool
    shown: str


@lru_cache(maxsize=64)
def _amount_in(unit: str) -> re.Pattern[str]:
    """Build the pattern of an amount from its first digit to the currency or unit it ends in.

    :param unit: The currency sign, or the name of a currency or a unit.
    :return: The pattern. A sign that starts the next amount (``7 \u20ac-9``) does not end this one.
    """
    sign = re.escape(unit).replace(r"\$", r"\\?\$")
    return re.compile(
        rf"\d(?:[\d.,{_SPACES}]{{0,23}}\d)?[{_FRACTIONS}]?{_AMOUNT_END}"
        rf"[^\S\n]{{0,8}}\\?{sign}"
        rf"{r'(?!\w)' if unit[-1].isalpha() else ''}"
        rf"(?![*_`\\]{{0,6}}[{_MINUS_SIGNS}]?[*_`\\]{{0,6}}\d)",
        re.IGNORECASE,
    )


def _parts_amounts(read: _Reading, at: int, currency: str, number: _Signed) -> bool:
    """Tell whether a currency ends the first of two amounts, or is one of a pair of names.

    :param read: The text (see :func:`_decode`).
    :param at: Index of the sign, with nothing but closing marks from it to the minus.
    :param currency: The sign, or the name of a currency, or any other character.
    :param number: The number after the minus.
    :return: True for the first currency of ``5 \u20ac-7 \u20ac``, ``5 K\u010d-7 K\u010d`` and
        ``5 \u20ac-\u20ac7``.
        A dash that writes ranges needs no second one (``5 \u20ac\u20137 per month``), except after a
        citation (``[1] \u20ac\u20137``). The minus of ``EUR-CZK 25.3`` parts the names of a rate.
    """
    if min(len(currency), len(number.currency)) > 1:
        return True
    if not _is_currency(currency) or number.currency not in ("", currency):
        return False
    before = islice(_shown_before(read, at, all_runs=True), _AMOUNT_LENGTH)
    amount = "".join(char for _at, char in before if char not in _HIDDEN_MARKS)[::-1]
    return bool(
        _AMOUNT_BEFORE.search(amount)
        and (
            number.currency
            or (number.minus in _RANGE_DASHES and not amount.rstrip().endswith("]"))
            or _amount_in(currency).match(read.text, number.digit)
            or _amount_in(currency).match(number.shown)
        )
    )


def _is_signed(read: _Reading, minus: int, number: _Signed) -> bool:
    """Tell whether the panel shows a minus before a number as its sign.

    The characters before the minus are read backwards until one decides (see
    :func:`_sign_after`). A quote, a pipe, a tilde, a backtick or a currency sign is seen through,
    so ``"-5"`` is signed and ``"3"-5`` is a range. So is an emphasis run that closes emphasis:
    ``**3**-5`` is a range and ``**Change:**-5`` is signed. A run that opens emphasis right before
    the minus makes it a sign (``**-5**``), and so does a star that is shown (``2*-5``, a product);
    an underscore that can open nothing is seen through (``x_-5``). Between two amounts that
    each end in the same currency sign the minus is a range (``5 mil. \u20ac-7 mil. \u20ac``), while
    ``[1] \u20ac-5`` is signed, and ``+/-5`` is a typed plus-minus sign. A minus that is doubled
    (``--5``) is a dash, and so is the one of a whole price with a number of its own after it
    (``5,-\u20ac 7``), while ``(3,-$5)`` holds a sign.

    :param read: The text (see :func:`_decode`).
    :param minus: Index of the minus in the shown text.
    :param number: The number after it.
    :return: True when the minus is a sign.
    """
    text = read.text
    if text[minus - 1 : minus] == text[minus] or _follows_amount(read, minus, number):
        return False
    after_comma = False
    for at, char in _shown_before(read, minus):
        if not char:
            return True
        if char == "/" and text[at - 1 : at] == "+":
            return False
        signed = _sign_after(char)
        if char == "," and number.blank and not after_comma:
            after_comma = True
        elif signed is not None:
            return signed or (after_comma and not char.isdecimal())
    return True


def _follows_amount(read: _Reading, minus: int, number: _Signed) -> bool:
    """Tell whether a minus parts two amounts, with nothing but closing marks before it.

    :param read: The text (see :func:`_decode`).
    :param minus: Index of the minus in the shown text.
    :param number: The number after it.
    :return: True for the minus of ``5 \u20ac-7 \u20ac`` and of ``**5 \u20ac**-\u20ac7``.
    """
    for at, char in _shown_before(read, minus):
        if _parts_amounts(read, at, char, number):
            return True
        # A star that is no emphasis mark is shown, as in a product.
        if char in ("", "*") or char not in _CLOSERS + "\\":
            return False
    return False


def _shown_before(read: _Reading, end: int, *, all_runs: bool = False) -> Iterator[tuple[int, str]]:
    """Read the shown characters before a place backwards, over emphasis runs and links.

    :param read: The text (see :func:`_decode`).
    :param end: Index of the place in the shown text, such as a minus.
    :param all_runs: Whether to pass over the runs too that make a minus after them a sign.
    :return: The index of each character and the character, the name of a currency in one piece
        (``K\u010d``, ``US$``), or nothing in its place for a run that makes a minus a sign (see
        :func:`_emphasis_runs`), which is the last. With ``all_runs`` every run and link passed over
        gives nothing in its place, so that a caller can count steps.
    """
    # In a doubtful text the bracket before a minus may be shown, and the minus is a sign after it.
    marks = {"none": "*_>", "hidden": "*_>)[]", "doubted": "*_>)]"}[read.links]
    at = end
    while at:
        char = read.text[at - 1]
        name = _CURRENCY_NAME.search(read.text, max(0, at - _CURRENCY_NAME_LENGTH), at)
        if name and name.end() == at:
            at = name.start()
            yield at, name[0].replace("\\", "")
            continue
        run = _emphasis_runs(read.written, read.every).get(at) if char in marks else None
        if not run:
            at -= 1
            yield at, char
            continue
        at, makes_sign = run
        if makes_sign or all_runs:
            yield at, ""
        if makes_sign and not all_runs:
            return


def _mark_cuts(
    text: str, address_rule: bool = True, every: bool = False
) -> tuple[tuple[int, int, str], ...]:
    """Find the marks to take out of a text, and what stands in place of each.

    Every underscore mark (see :func:`_underscore_marks`) goes, and so does what the panel hides of
    a link or an image (see :func:`_link_parts`): left in, the brackets of ``[5](u)`` would make its
    5 a citation. Star runs stay, since a star glues nothing, except where one parts a sign from its
    digit. Every minus before a number is judged once, here, on the text as it is shown (see
    :func:`_is_signed`), so that nothing a later step masks or drops changes it:

    - A sign that the scan would not see as one gets a break (``_BREAK``) in front, whose line
      break is whitespace: ``"-5"`` and ``**-5**`` are -5. A mark right before the minus is
      replaced by that break, and otherwise the break is an insertion of its own, which keeps the
      minus in place.
    - What stands between a sign and its digit (marks, backticks, the hidden parts of a link, a
      currency sign and its blanks) is replaced by nothing, so ``x -_5_``, ``-**5**``, ``-[5](u)``
      and ``-$5`` are -5, and ``[4,-_5]`` is 4 and -5, because no citation forms across the break.
    - Every other mark is replaced by ``_DROPPED``, which is no whitespace, so it never makes a sign
      (``_20_-40`` is a range, not 20 and -40), and no word character, so it glues nothing. No
      citation, date, ordinal or thousands pattern crosses it, and a bare URL, which ends at
      whitespace, runs on through it and stays whole.

    The address rule: inside a bare URL every mark is replaced by ``_DROPPED`` and no break goes in,
    wherever a minus is, because a break would end the address and leave its digits to be read. The
    grounding texts do not use the rule: they are scanned with their addresses, the targets of
    links and what an image holds included, so the digits of an address ground what they state, and
    a run there is read as anywhere else. Of a link they lose the opening bracket alone, after which
    the scan would take a range's minus for a sign.

    :param text: The answer or a grounding text, with the invisible characters already removed.
    :param address_rule: Whether addresses are dropped, and a bare URL keeps its marks as
        ``_DROPPED``; false for a grounding text.
    :param every: Whether to decode the references too that are shown as they are written.
    :return: ``(start, end, filler)`` for each mark, in order and apart, and for each break put
        in front of a minus a zero-width ``(start, start, filler)``, all in the text that
        :func:`_decode` gives.
    """
    read = _decode(text, every)
    parts = _link_parts(read)
    text = read.text
    addresses = _address_mask(read, parts)
    cuts = {
        end: (start, end, _DROPPED)
        for start, end in _underscore_marks(read.written, every)
        if not address_rule or addresses[start] != _HIDDEN
    }
    cuts |= {
        end: (start, end, _DROPPED)
        for start, (end, opens) in parts.items()
        if opens or address_rule
    }
    for minus, digit in _signs(read, parts, addresses, address_rule):
        after = minus + 1
        # A grounding keeps what stood between the sign and its digit, in front of the sign.
        kept = "" if address_rule else text[after:digit].replace("_", _DROPPED)
        if minus in cuts:
            cuts[minus] = (cuts[minus][0], minus, kept + _BREAK)
        elif digit > after or not _has_minus_sign(text, after):
            cuts[minus] = (minus, minus, kept + _BREAK)
        for end in range(after + 1, digit + 1):
            cuts.pop(end, None)
        if digit > after:
            cuts[digit] = (after, digit, "")
    return tuple(sorted(cuts.values()))


def _signs(
    read: _Reading, parts: dict[int, tuple[int, bool]], addresses: bytearray, address_rule: bool
) -> Iterator[tuple[int, int]]:
    """Find the minus signs of numbers.

    :param read: The text (see :func:`_decode`).
    :param parts: The hidden parts (see :func:`_link_parts`).
    :param addresses: The characters of addresses (see :func:`_address_mask`).
    :param address_rule: Whether to pass over them (see :func:`_mark_cuts`). Without it a minus
        that ends an address still signs no number after the blank that ends it.
    :return: The index of each sign and of the digit after it. A sign between the two is none.
    """
    passed = 0
    for found in _MINUS.finditer(read.text):
        minus = found.start()
        if minus < passed or (address_rule and addresses[minus]):
            continue
        number = _number_after(read.text, parts, minus + 1)
        if number is None or (number.blank and addresses[minus] == _BARE):
            continue
        if not _in_one_paragraph(read, minus, number.digit):
            continue
        if _is_signed(read, minus, number):
            passed = number.digit
            yield minus, number.digit


@lru_cache(maxsize=32)
def _paragraph_ranges(text: str) -> tuple[tuple[int, int], ...]:
    """Find the blocks of a text whose line breaks the panel shows as spaces, for all its minuses.

    :param text: The text, with the invisible characters already removed.
    :return: The range of each, in order, and none for a text the parser cannot read.
    """
    try:
        return tuple(flowing_ranges(text))
    except ValueError:  # a lone surrogate, which ``_list_breaks`` logs
        return ()


def _in_one_paragraph(read: _Reading, minus: int, digit: int) -> bool:
    """Tell whether a minus and the number after it stand in one paragraph, heading or HTML block.

    :param read: The text (see :func:`_decode`).
    :param minus: Index of the minus in the shown text.
    :param digit: Index of the first digit of the number.
    :return: True on one line, and across a line break that the panel shows as a space.
    """
    if "\n" not in read.text[minus:digit]:
        return True
    blocks = _paragraph_ranges(read.written)
    at = bisect_left(blocks, (read.index[minus] + 1,)) - 1
    return at >= 0 and read.index[digit] < blocks[at][1]


def _number_after(text: str, parts: dict[int, tuple[int, bool]], at: int) -> _Signed | None:
    """Find the number that follows a minus over marks, hidden parts of links and a currency.

    One currency may stand before the digit, a sign, escaped or not, or a name, with blanks after it
    (``-$5``, ``-\u20ac 5``, ``-\\$5``, ``-CZK 5``). A blank right after the minus ends the
    search: the minus is then a dash.

    :param text: The shown text.
    :param parts: The hidden parts (see :func:`_link_parts`).
    :param at: Index after the minus.
    :return: The number, or None when something else follows.
    """
    minus, currency, blank = text[at - 1], "", False
    while at < len(text):
        char = text[at]
        if at in parts:
            at = parts[at][0]
            continue
        if currency and char.isspace():
            blank = True
        elif not currency and (name := _CURRENCY_NAME.match(text, at)):
            currency = name[0].replace("\\", "")
            at = name.end()
            continue
        elif not currency and unicodedata.category(char) == "Sc":
            currency = char
        elif char not in _SIGN_MARKS and not text.startswith("\\$", at):
            break
        at += 1
    if not text[at : at + 1].isdecimal():
        return None
    return _Signed(minus, at, currency, blank, _amount_text(text, parts, at))


def _amount_text(text: str, parts: dict[int, tuple[int, bool]], at: int) -> str:
    """Give the text from a place on, as far as an amount goes, without marks and links.

    :param text: The shown text.
    :param parts: The hidden parts (see :func:`_link_parts`).
    :param at: Index of the first digit of the amount.
    :return: The characters of at most ``_AMOUNT_LENGTH`` steps.
    """
    shown: list[str] = []
    for _step in range(_AMOUNT_LENGTH):
        if at >= len(text):
            break
        if at in parts:
            at = parts[at][0]
            continue
        shown.append(text[at])
        at += 1
    return "".join(char for char in shown if char not in _HIDDEN_MARKS)


def _take_out_marks(
    text: str, index: list[int], cuts: tuple[tuple[int, int, str], ...]
) -> tuple[str, list[int]]:
    """Take the emphasis marks out of a text and put its breaks in, and keep each origin.

    This is the one place that takes marks out, for the answer, for the drops that a copy must
    follow and for the grounding texts, so that all three read the same text (the grounding
    texts without the address rule, see :func:`_mark_cuts`).

    :param text: The text to change; it may be the first text with copies masked.
    :param index: For each character of ``text``, the position it came from in the first text,
        the one ``cuts`` were found in.
    :param cuts: The marks of the first text and their fillers (see :func:`_mark_cuts`). A
        masked copy of a name keeps its underscores, stars and minus signs (see ``_COPY_RUN``), and
        a backtick between a minus and a digit starts a masked run of its own, so every cut is in
        ``index`` whole, and each is found by the position of its first character. A zero-width
        cut is an insertion in front of the character at its position, which it leaves in place.
    :return: The new text and its index; a filler maps to where its cut started.
    """
    pieces: list[str] = []
    origins: list[int] = []
    position = 0
    for first, last, filler in cuts:
        start, end = bisect_left(index, first), bisect_left(index, last)
        pieces += [text[position:start], filler]
        origins += [*index[position:start], *[index[start]] * len(filler)]
        position = end
    pieces.append(text[position:])
    origins += index[position:]
    return "".join(pieces), origins


def strip_citations(text: str) -> str:
    """Remove citation-like brackets from a text, and the target of a link after one.

    The brackets are those :func:`check_citations` reads. A bracket that is not a
    citation, such as ``[11.54, 14.19]``, stays. The chat service uses this on earlier answers in
    the history, whose ``[n]`` numbers mean nothing in a new turn.

    :param text: The text to clean.
    :return: The text with each citation replaced by one space.
    """
    ranges: list[tuple[int, int]] = []
    position = 0
    for start, end, _numbers in _citation_spans(text):
        if start < position:  # inside the target of the one before
            continue
        link = _LINK_AFTER.match(text, end)
        position = link.end() if link else end
        ranges.append((start, position))
    return _replace_ranges(text, ranges, " ")


def unlink_citations(text: str, source_numbers: Collection[int]) -> str:
    """Make no link of a citation that :func:`remove_citations` removes, whatever follows it.

    What the reader is not shown must not be reported: the 1 of ``[1](https://...)`` is then a
    citation for the number check, and not the text of a link.

    :param text: The answer, before its citations are removed.
    :param source_numbers: The source numbers handed out this turn, one-based.
    :return: The text without the target that goes with such a citation, and with a blank before a
        bracket that would make another link of it.
    """
    pieces: list[str] = []
    position = 0
    for _start, end, numbers in _citation_spans(text):
        if end < position or not numbers <= set(source_numbers):
            continue
        link = _LINK_AFTER.match(text, end)
        pieces.append(text[position:end])
        position = link.end() if link else end
        if text[position : position + 1] in ("(", "["):
            pieces.append(" ")
    return "".join([*pieces, text[position:]])


class _DropStep(NamedTuple):
    """One drop the plain scan makes before it reads a word.

    :ivar find: Finds the ranges to drop in the text the step before left.
    :ivar filler: What stands for each range.
    :ivar is_drop: Whether the range is a citation or a date (what a copy that overlaps one must
        leave as written).
    :ivar reads: ``markup``, for the citations, and ``address`` look at the text as it is written,
        where a decoded character is no part of a citation or an address (a decoded blank ends an
        address); ``shown`` looks at it as it is shown.
    """

    find: Callable[[str], list[tuple[int, int]]]
    filler: str
    is_drop: bool
    reads: Literal["markup", "address", "shown"]


# The drops, in order. ``_strip_answer`` runs the steps and ``_drop_marks`` follows them to the
# text; the ordinals that come after them are marked by ``_drop_marks`` as well.
_DROP_STEPS = (
    _DropStep(
        lambda text: [m.span() for m in _BARE_URL.finditer(text)], _DROPPED, False, "address"
    ),
    _DropStep(
        lambda text: [(start, end) for start, end, _numbers in _citation_spans(text)],
        _DROPPED,
        True,
        "markup",
    ),
    _DropStep(lambda text: [m.span() for m in _DATE_ISO.finditer(text)], _DROPPED, True, "shown"),
    _DropStep(
        lambda text: [m.span() for m in _DATE_DOTTED.finditer(text)], _DROPPED, True, "shown"
    ),
)


def _step_ranges(
    step: _DropStep, read: _Reading, text: str, index: list[int]
) -> list[tuple[int, int]]:
    """Find the ranges a drop step takes out of a text derived from the shown one."""
    if step.reads == "markup" and not read.cites:
        return []
    if step.reads != "shown":
        text = read.as_written(text, index, blanks=step.reads == "address")
    return step.find(text)


_NAME_SEPARATORS = str.maketrans(dict.fromkeys(f"_{_HYPHENS}", " "))


def _normal_name(content: str) -> str:
    """Read the text inside a bracket as an internal name is compared.

    :param content: The text between the brackets.
    :return: The text in lowercase, with ``_`` and the hyphens read as a space and each run of
        whitespace as one space.
    """
    return " ".join(content.translate(_NAME_SEPARATORS).split()).lower()


# The names a model writes in brackets as if they were citations, though they are not sources:
# the tags that wrap what the model is shown (``ASSISTANT_TAGS`` of
# ``api/assistant/agent/prompt.py``), the system prompt, the tool results and the tool names
# themselves, and the source words with no number. The ones that are no tag are the forms found in
# recorded answers; a fixed list, so that a formula such as ``[a_ij]`` or a placeholder such as
# ``[TODO]`` stays. Written as :func:`_normal_name` reads them.
_INTERNAL_NAMES = frozenset(map(_normal_name, ASSISTANT_TAGS)) | {
    "project result",
    "tool result",
    "tool results",
    "search docs",
    "get project",
    "list my projects",
    "get project result",
    "get project opinions",
    "system instruction",
    "system instructions",
    "source",
    "sources",
    "doc",
    "document",
    "documents",
    "data",
    "zdroj",
    "zdroje",
}

# Spaces and tabs, not line breaks: what is dropped along with a citation.
_BLANKS = " \t\u00a0\u202f"
_OPENERS = {"]": "[", "\u3011": "\u3010"}
# What stands right before several numbers in brackets that are a value, a range or a list and no
# citation (``The scale is [1-5]``, ``hodnoty [1, 2, 3]``, ``x \in [1, 5]``): a closed list of
# words that a value follows, in English and Czech, or an equals or element sign. One number after
# such a word is a citation still, as in ``how close the mean and the median are [1]``.
_VALUE_WORDS = (
    *("is", "are", "was", "were", "equals?", "of", "between"),
    *("scales?", "ranges?", "intervals?", "values?", "number"),
    *("je", "jsou", "byl[aoiy]?", "mezi"),
    *("\u0161k\u00e1l(?:a|y|e|u|ou)", "stupnic(?:e|i|\u00ed)", "interval(?:u|em|y)"),
    *("rozsah(?:u|em)?", "rozmez\u00ed", "hodnot(?:a|y|\u011b|u|ou|\u00e1ch|ami)?"),
    "\u010d\u00edsl(?:o|u|em)",
)
_VALUE_BEFORE = re.compile(
    rf"(?:(?<![^\W_])(?:{'|'.join(_VALUE_WORDS)})[*_]*:?|[=\u2208]|\\in)[\s*_]*\Z", re.IGNORECASE
)
_VALUE_BEFORE_LENGTH = 24
# A run of backticks, or a line break with the blanks after it and, in group 1, the next one.
_CODE_MARK = re.compile(r"`+|\n[ \t\r]*(\n)?")
# What ends a paragraph, and with it the reach of a code span.
_BLANK_LINE = re.compile(r"\n[ \t\r]*\n")
_FENCE_LENGTH = 3
# What may stand on a line before the backticks that fence a block: blanks, quote and list marks.
_FENCE_BEFORE = re.compile(r"(?:\A|\n)(?:[ \t>]|(?:[-*+]|\d+[.)])[ \t])*\Z")
# What a link target is read in: not yet started, waiting for its parenthesis, inside it.
# ``_NAME_AHEAD``: an internal name has just closed, and a ``(`` right after it keeps it as the
# text of a markdown link.
_NO_LINK, _LINK_AHEAD, _LINK_OPEN, _NAME_AHEAD = range(4)


def remove_citations(
    text: str, source_numbers: Collection[int], *, own_texts: Iterable[str] = ()
) -> str:
    """Remove citation-like brackets, with the link target and the blanks around them.

    A bracket that writes numbers (``[2]``, ``[source 2]``, ``\u30103\u3011``, ``[1, 2]``,
    ``[1-3]``) is a citation and goes only when every number in it is one of ``source_numbers``, so
    that ``[4]`` with three sources, ``[0, 1]``, ``[1, 5]``, ``[5, 5, 5]`` and the fuzzy number
    ``[6, 8, 11]`` stay, and so does every number when the turn has no source. Several numbers
    without a label stay as well where they are a value: right after a word or a sign that a value
    follows (``The scale is [1-3]``, see ``_VALUE_WORDS``), or with a number written twice (``[1, 1,
    2]``). Nothing in code is removed, in a span between backticks or in a block fenced with them.
    Brackets are taken innermost first, so ``[[1]2]`` goes whole. Each citation goes together with
    the spaces and tabs before it and with a markdown link target right after it, so that ``The
    midpoint [1].`` reads ``The midpoint.``. A citation that opens a line keeps the indent before it
    instead, and takes the blanks after it. A bracket whose whole content is one of a fixed set of
    internal names that models write as if they were sources (``[project_data]``,
    ``[earlier_answer]``, ``[Tool Result]``, ``[search_docs]``, ``[System Instruction]``,
    ``[source]``, ``[data]``; case, ``_``, hyphens and whitespace are alike) goes the same way as a
    citation, except that a name followed at once by ``(`` is the text of a markdown link and stays
    with it. A name whose bracket the end of the text leaves open (``[project_data`` in an answer
    cut short) goes too, and then the one around it if that is now one; inside a code span or a
    fenced block that the end cuts short it stays. A name that one of ``own_texts`` holds in
    brackets is not one for this text and stays, closed or not. A bracket that is neither, such as
    ``[11.54, 14.19]``, ``[a_ij]`` or ``[TODO]``, stays. Unlike :func:`strip_citations`, which
    leaves a space, this returns text meant to be shown. The result has none of them left.

    :param text: The text to clean.
    :param source_numbers: The source numbers handed out this turn, one-based.
    :param own_texts: The person's own words and data, whose bracketed names stay.
    :return: The text without its citations.
    """
    remover = CitationStreamFilter(source_numbers, own_texts=own_texts)
    return remover.feed(text) + remover.finish()


class CitationStreamFilter:
    """Removes citations and bracketed internal names from an answer as its pieces arrive,
    by the rule of :func:`remove_citations`.

    The reading carries over from one piece to the next, so the pieces let out joined are
    exactly ``remove_citations`` of the whole text, however it was cut, in time that grows
    with its length. Text is held back while a later character may still take it away: from
    a bracket nothing has closed yet, the spaces at the end, which a citation after them
    would take, a link target that has not closed, and a closed internal name until the next
    character shows whether it is the text of a link. A backtick holds the text after it until the
    code it opens ends, or until the paragraph does. A bracket that never closes holds the
    rest of the answer until :meth:`finish`, which removes an internal name left open there, and
    so does a fenced block. Outside code each character is read a bounded number of times, so the
    work grows with the length of the text.
    """

    def __init__(self, source_numbers: Collection[int], *, own_texts: Iterable[str] = ()) -> None:
        """Start with no text read and none let out.

        :param source_numbers: The source numbers handed out this turn, one-based.
        :param own_texts: The person's own words and data, whose bracketed names stay.
        """
        self._source_numbers = frozenset(source_numbers)
        self._names = _INTERNAL_NAMES - {
            _normal_name(match[1] or match[2] or "")
            for own in own_texts
            for match in _BRACKET.finditer(own)
        }
        self._cut_span: int | None = None  # The last backtick the end left inside no code.
        self._out: list[str] = []  # What is kept and not yet let out.
        self._base = 0  # How many characters were let out.
        self._last = ""  # The last few of them.
        self._raw = ""  # What is not read yet: a backtick, and what may be code after it.
        self._searched = 0  # How far the end of that code was looked for.
        self._text_end = 0  # Just past the last kept character that is not a blank.
        self._kept_at = -1  # Where the last closing bracket that stayed in the text is.
        # Unclosed brackets of each kind: position, and the text end before it.
        self._open: dict[str, list[tuple[int, int]]] = {"[": [], "\u3010": []}
        self._link = _NO_LINK
        self._target: list[str] = []  # What follows the parenthesis of a link target.
        # The internal name just closed, still in the kept text: where its bracket opens, the text
        # end before it, and where the last kept closing bracket was before it.
        self._name: tuple[int, int, int] = (0, 0, -1)
        self._skip_blanks = False

    def feed(self, piece: str) -> str:
        """Take the next piece of the answer.

        :param piece: The raw text that arrived.
        :return: The text that can now be shown, empty while it is held back.
        """
        self._raw += piece
        self._read_raw()
        # What may still change starts at the blanks before the outermost open bracket, or
        # at the blanks that end the text.
        opened = [stack[0] for stack in self._open.values() if stack]
        held = min(opened)[1] if opened else self._text_end
        if self._link == _NAME_AHEAD:
            held = min(held, self._name[1])
        return self._take(held - self._base)

    def finish(self) -> str:
        """Release what is still held back, once the whole answer has been fed, without the
        internal names that the end of the answer left open.

        :return: The rest of the answer without citations.
        """
        self._read_raw(final=True)
        pending: deque[str] = deque()
        while True:
            if self._link == _NAME_AHEAD:
                self._remove_name()
            elif self._link == _LINK_OPEN:
                pending.extend(["(", *self._target])
            self._link = _NO_LINK
            if not pending:
                break
            self._read(pending)
        self._remove_unclosed_names()
        return self._take(len(self._out))

    def _take(self, count: int) -> str:
        """Let out the first ``count`` kept characters."""
        text = "".join(self._out[:count])
        self._last = (self._last + text)[-_VALUE_BEFORE_LENGTH:]
        del self._out[:count]
        self._base += count
        return text

    def _read_raw(self, final: bool = False) -> None:
        """Read what has arrived, and leave what may be code while its end is not known.

        :param final: Whether nothing more arrives.
        """
        while self._raw:
            start = self._raw.find("`")
            if start < 0:
                start = len(self._raw)
            self._read(deque(self._raw[:start]))
            self._raw = self._raw[start:]
            ticks = len(self._raw) - len(self._raw.lstrip("`"))
            before = self._text_before(len(self._out))
            fence = ticks >= _FENCE_LENGTH and _FENCE_BEFORE.search(before) is not None
            end = self._code_end(ticks, fence, final)
            if end is None:
                return
            self._place_code(self._raw[: end or ticks])
            # No code, though the search ran to the end of the answer: the span was cut short
            # there, not ended by its paragraph. A backtick in a link target is no part of the text.
            cut_short = ticks and end == 0 and self._searched == len(self._raw)
            if cut_short and self._link != _LINK_OPEN:
                self._cut_span = self._base + len(self._out) - 1
            self._raw, self._searched = self._raw[end or ticks :], 0

    def _code_end(self, ticks: int, fence: bool, final: bool) -> int | None:
        """Find where the code that starts the unread text ends.

        A run of as many backticks ends a span, which does not go on past its paragraph. A fenced
        block ends at as many or more, holds blank lines, and goes on to the end of the answer when
        nothing closes it.

        :param ticks: How many backticks open it.
        :param fence: Whether they fence a block.
        :param final: Whether nothing more arrives.
        :return: The index after it, 0 when the backticks open no code, None while it is not known.
        """
        for mark in _CODE_MARK.finditer(self._raw, max(self._searched, ticks)):
            if mark.end() == len(self._raw) and not final:
                self._searched = mark.start()
                return None
            if mark[1] and not fence:
                return 0
            run = mark[0].count("`")
            if run == ticks or (fence and run > ticks):
                return mark.end()
        self._searched = len(self._raw)
        if not final:
            return None
        return len(self._raw) if fence else 0

    def _text_before(self, end: int) -> str:
        """Give the last few characters before a place in the kept text, let out or not."""
        kept = "".join(self._out[max(0, end - _VALUE_BEFORE_LENGTH) : end])
        return (self._last + kept)[-_VALUE_BEFORE_LENGTH:]

    def _place_code(self, code: str) -> None:
        """Keep code as it is written, whatever brackets it holds."""
        # The first backtick settles a link or a name before it. Inside a target, all is target.
        self._read(deque(code[:1]))
        if self._link == _LINK_OPEN:
            self._read(deque(code[1:]))
            return
        for char in code[1:]:
            self._append(char)

    def _read(self, queue: deque[str]) -> None:
        """Read characters until the queue is empty; a failed link target is queued again."""
        while queue:
            char = queue.popleft()
            if not self._follow_link(char, queue):
                self._place(char)

    def _follow_link(self, char: str, queue: deque[str]) -> bool:
        """Settle what the link state does with a character.

        :param char: The character just taken from the queue.
        :param queue: The characters still to read; a failed link target is queued again.
        :return: True when the character belongs to a link target and is consumed, False when
            it is ordinary text that still has to be placed.
        """
        if self._link == _NAME_AHEAD:
            if char != "(":
                self._remove_name()
            self._link = _NO_LINK
            return False
        if self._link == _LINK_AHEAD:
            self._link = _NO_LINK
            if char == "(":
                self._link, self._target = _LINK_OPEN, []
                return True
            return False
        if self._link == _LINK_OPEN:
            self._read_target(char, queue)
            return True
        return False

    def _read_target(self, char: str, queue: deque[str]) -> None:
        """Take a character of a link target, or give the target up as ordinary text."""
        if char == ")":
            self._link = _NO_LINK
        elif char in "()[]" or char.isspace():
            # Not a link target after all: read it again as ordinary text.
            self._link = _NO_LINK
            queue.extendleft(reversed(["(", *self._target, char]))
        else:
            self._target.append(char)

    def _place(self, char: str) -> None:
        """Keep a character, or open or close a bracket; blanks after a removed citation go."""
        if self._skip_blanks:
            if char in _BLANKS:
                return
            self._skip_blanks = False
        if char in self._open:
            self._open[char].append((self._base + len(self._out), self._text_end))
            self._append(char)
        elif char in _OPENERS:
            self._close(char)
        else:
            self._append(char)

    def _append(self, char: str) -> None:
        """Keep a character."""
        self._out.append(char)
        if char not in _BLANKS:
            self._text_end = self._base + len(self._out)

    def _keep(self, closer: str) -> None:
        """Keep a closing bracket that does not close a citation."""
        self._kept_at = self._base + len(self._out)
        self._append(closer)

    def _is_removable(self, content: str, before: int) -> bool:
        """Tell whether the text inside a bracket is a citation that has to go.

        :param content: The text between the brackets.
        :param before: The text end before the bracket.
        """
        numbers = _cited_numbers(content)
        if numbers is None or not numbers <= self._source_numbers:
            return False
        written = re.findall(r"\d+", content)
        if len(written) == 1 or _LABEL_WORD.search(content):
            return True
        if len(set(map(int, written))) < len(written):
            return False
        return not _VALUE_BEFORE.search(self._text_before(before - self._base))

    def _close(self, closer: str) -> None:
        """Close the innermost open bracket of the closer's kind, dropping it if a citation."""
        stack = self._open[_OPENERS[closer]]
        if not stack:
            self._keep(closer)
            return
        start, before = stack.pop()
        for others in self._open.values():
            while others and others[-1][0] > start:
                others.pop()
        # A closing bracket that stayed is in the way of every bracket around it, so those are
        # not read again: a citation holds digits, labels and separators, never a bracket.
        content = "".join(self._out[start - self._base + 1 :]) if self._kept_at < start else None
        if content is not None and _normal_name(content) in self._names:
            # Kept for now: a ``(`` next makes it the text of a link, anything else removes it.
            self._name = (start, before, self._kept_at)
            self._keep(closer)
            self._link = _NAME_AHEAD
            return
        if content is None or not self._is_removable(content, before):
            self._keep(closer)
            return
        self._remove(start, before)
        self._link = _LINK_AHEAD

    def _remove(self, start: int, before: int) -> None:
        """Remove the kept text from a citation's opening bracket on, and the blanks before it."""
        previous = self._out[before - self._base - 1] if before > self._base else self._last[-1:]
        self._skip_blanks = previous in ("", "\n", "\r")
        del self._out[(start if self._skip_blanks else before) - self._base :]
        self._text_end = before

    def _remove_name(self) -> None:
        """Remove the internal name just closed, which no ``(`` followed."""
        start, before, self._kept_at = self._name
        self._remove(start, before)

    def _remove_unclosed_names(self) -> None:
        """Remove the internal names whose brackets the end of the answer left open.

        The innermost open bracket goes when all that follows it is a name, then the one that is
        innermost after that, and so on. A bracket inside a code span that the end cut short
        stays. A removed citation may have left a blank line in the kept text, which ends the
        span after all, as it would when the text is read again. All the text from the backtick on
        is still kept here, as nothing was let out while the end of its code was looked for.
        """
        code_from = len(self._out) + self._base  # Where the cut span starts: nowhere without one.
        if self._cut_span is not None:
            span = "".join(self._out[self._cut_span - self._base :])
            if not _BLANK_LINE.search(span):
                code_from = self._cut_span
        while opened := [stack for stack in self._open.values() if stack]:
            stack = max(opened, key=lambda positions: positions[-1])
            start, before = stack[-1]
            if start > code_from:
                return
            if _normal_name("".join(self._out[start - self._base + 1 :])) not in self._names:
                return
            stack.pop()
            self._remove(start, before)


def _drop_ordinals(text: str) -> str:
    """Remove the numbers of Czech ordinals, such as the ``2.`` in ``Ve 2. kroku``.

    An ordinal is a number of one or two digits and a dot before one of the words of
    ``_ORDINAL_WORDS`` or ``_ORDINAL_ABBREVIATIONS``, or each number of a run joined by a
    conjunction, a comma or a dash that ends in such a word (``11. a 12. hodnota``). A run holds at
    most ten numbers, so that the scan stays linear; in a longer run the numbers before the last ten
    are checked. No run starts at a number right after a comma with no blank, so a longer run whose
    links are all such commas is checked whole. The number and its dot go, each one of a run, and
    the words stay. The same number before any other word (``57. million``, ``12. units``) stays and
    is checked.

    :param text: The text to clean.
    :return: The text without the numbers of the ordinals.
    """
    return _ORDINAL.sub(lambda match: _ORDINAL_NUMBER.sub("", match[0]), text)


def _word_drops(text: str) -> list[tuple[int, int]]:
    """Find the digits of names and identifiers that a scan drops, as in ``v1.2.3``, ``COVID-19``.

    A word that holds both a letter and a digit (``v1``, ``Qwen3``, ``doc1``, ``1st``,
    ``H2O``) stays as it is, because the neighbour rule of :func:`_scan_numbers` already
    skips the digits glued to its letters; only its dot- or comma-joined digit tail
    (``v1.2.3``, ``Qwen3,5``) is found, so that the tail is not read as a
    number of its own. A hyphen-joined digit run after such a word stays and is checked.
    A word made of letters that starts with a capital, a hyphen and a digit run
    (``COVID-19``, ``GPT-4``, ``ISO-8601``, ``\u010cSN-73``) is a name and goes whole, unless it is a
    currency or the unit of the number before it (see :func:`_is_unit`), or the end of a word that a
    raised or lowered character joins (``W/m\u00b2K-0.30``), or its digits go on with a group that
    starts with 0, as no number does (``Change-5 000``). A
    lowercase word before a hyphen (``error-15.3``, ``peak-3``, ``n-1``) is not a name.
    A word that starts right after a word character (``84.3W-1``, ``12.5m2``) is left
    alone: the number glued to it is judged by the neighbour rule. A name after a dot
    (``docs.GPT-4``) is a name like any other.

    :param text: The text to scan.
    :return: A ``(start, end)`` pair per dropped token, in order and apart.
    """
    drops: list[tuple[int, int]] = []
    for match in _WORD.finditer(text):
        word, hyphen, tail = match.groups()
        if not word.isdecimal() and any(char.isdecimal() for char in word):
            if not hyphen and tail and not _CURRENCY_AND_DIGITS.fullmatch(word):
                drops.append((match.start() + len(word), match.end()))
        elif hyphen and word.isalpha() and word[0].isupper():
            start = match.start()
            joined = _WORD_AND_MARKS.search(text, max(0, start - 5), start)
            thousands = not tail and _THOUSANDS_BEHIND.match(text, match.end())
            if not joined and not thousands and not _is_unit(text, match):
                drops.append(match.span())
    return drops


def _is_unit(text: str, match: re.Match[str]) -> bool:
    """Tell whether the word before a hyphen and digits is a currency or the unit of a number.

    :param text: The text to scan.
    :param match: The word with its hyphen and digits, a match of ``_WORD``.
    :return: True for ``EUR-5``, for ``5 MW-7`` and for a word that follows both numbers
        (``5 Points-7 Points``); false for ``5 GPT-4 runs``.
    """
    word = match[1]
    if _CURRENCY_NAME.fullmatch(word):
        return True
    if not _AMOUNT_BEFORE.search(text, max(0, match.start() - _AMOUNT_LENGTH), match.start()):
        return False
    if word in _CAPITAL_UNITS:
        return True
    second = match.start(2) + 1
    # The look for the word comes first, because each word needs a pattern of its own.
    near = word in text[second : second + _AMOUNT_LENGTH]
    amount = _amount_in(word).match(text, second) if near else None
    return amount is not None and amount[0].endswith(word)


def _mask_copies(
    read: _Reading, copies: Iterable[str], kept: Iterable[str], units: Collection[str]
) -> tuple[str, list[int], list[tuple[int, int]]]:
    """Replace every verbatim copy of a free-text field in a text by a filler.

    A copy is a field as the model was shown it, matched case-sensitively and as a whole word
    sequence (see ``_COPY_BEFORE``, ``_UNIT_BEFORE`` and ``_COPY_AFTER``); any run of whitespace in
    the field matches any run of whitespace in the text. A field that ends in ``...`` was cut to its
    limit and is matched without the dots. A field is a copy only when, after that, it has at least
    4 characters and a letter, or in a scale unit a currency sign. The longest copy is tried first.
    The pattern is built from escaped literals only, so matching is linear in the text.

    The kept fields are matched the same way, among the others and longest first, but their
    matches stay as written: they decide which copy covers an occurrence, and a shorter
    copy inside a kept one masks nothing. A field in both lists is kept.

    A word of size that starts a copy stays, as in the unit ``mil. K\u010d``, because it belongs
    to the number before it. The filler keeps the whitespace, the round and the square brackets,
    the decoration characters ``> # * _`` and the minus signs (``_MINUS_SIGNS``) of the copy,
    which the plain scan reads as they are (a bracket pairs with another, a minus sign before a
    number is its sign, as in ``Alpha \u2212_5_`` after a name ``Alpha \u2212``), and replaces
    every run of the other characters by a dropped token. A bare URL stops at whitespace, so one
    that runs into a copy ends where the plain scan ends it, and no digit of the copy is left. A
    link is found in the text before the copies are masked, and keeps its brackets. A scheme
    (``https://``) is kept wherever it is in the copy, so that a URL that starts inside the copy
    still runs on past its end, a bracket included, as in the plain scan; a copy that starts
    with one gets no letter in front. A scheme the copy cuts is kept the same way: its first
    part at the end of the copy (``Visit http:`` before ``//x.y``) and its slashes at the start
    (``//x.y/a`` after ``https:``).

    The part of a copy that lies in a citation-like bracket, a date or a Czech ordinal of the text
    stays as written, as the plain scan drops the whole citation or date and a filler inside it
    would leave the rest to be read (``[Source 1, 3]`` with a name ``Source 1``, ``On 1. 2. 2027
    Plan 5`` with a name ``2027 Plan 5``); whether a number is an ordinal depends on the words
    after it, so a masked word would change that (``Ve 2. kroku 2027`` with a name ``kroku 2027``:
    the number and the word stay as written). The rest of the copy is masked as above, so its
    digits are hidden (the ``5``, the ``2027``). What is a citation, a date or an ordinal is
    decided as the plain scan decides it, after it has dropped the links' targets and the bare URLs
    (see :func:`_drop_marks`), so a copy in a URL, or in a citation or a date that a URL cuts, is
    masked as any other.

    The copies are found in the text as it is shown, with the list markers still in it, as
    :func:`repeated_names` finds them, so a name that starts at a numbering marker (``1. Alpha
    500`` at the start of a line) is a copy there. A numbering marker is masked with the rest of
    the name, and the caller breaks it off afterwards (see :func:`break_ranges`) at the places
    the index gives, whole, so the filler that stands for its digits goes with it. A reported
    marker keeps its digits, which the copy masks like any other.

    :param read: The answer, with the invisible characters already removed (see :func:`_decode`).
    :param copies: The fields the model was shown, as it was shown them.
    :param kept: Fields to find but not to mask.
    :param units: Those of the fields that are scale units.
    :return: The shown text with each copy replaced by the filler of a dropped token, for each of
        its characters the position it came from in the shown text, and what the plain scan drops
        as the digits of a name or an identifier, as ranges of the shown text. A word that a copy
        ends inside (``Team A1__b,5`` with a name ``Team A1``) loses the part that makes it one, so
        the caller drops these ranges too. There are none when there is no copy to look for.
    """
    held = _copy_prefixes(kept, units)
    found = sorted(_copy_prefixes(copies, units) | held, key=len, reverse=True)
    text = read.text
    index = list(range(len(text)))
    if not found:
        return text, index, []
    marks, words, numbers = _drop_marks(read)
    ranges: list[tuple[int, int]] = []
    for match in _find_copies(text, found, _copy_prefixes(units, units), numbers):
        if " ".join(match[0].split()) in held:
            continue
        # A size that starts a unit (``mil. K\u010d``) belongs to the number before it as well.
        size = _SIZE_WORD.match(match[0])
        offset = match.start() + (size.end() if size else 0)
        for i, part in enumerate(_URL_SCHEME.split(text[offset : match.end()])):
            if i % 2 == 0:
                ranges += _ranges_outside_drops(part, marks, offset)
            offset += len(part)
    return *_replace_mapped(text, index, ranges, _DROPPED), words


def _ranges_outside_drops(part: str, marks: bytearray, start: int) -> list[tuple[int, int]]:
    """Find the runs of a part of a copy to mask, which are those outside every drop.

    :param part: A piece of a copy, with no scheme in it.
    :param marks: The drop marks of the whole text (see :func:`_drop_marks`).
    :param start: Where ``part`` starts in the text.
    :return: The ``(start, end)`` range in the text of each run of the part's other characters.
    """
    flags = bytes(marks[start : start + len(part)])
    ranges = []
    for found in _MARK_RUN.finditer(flags):
        if not flags[found.start()]:
            piece = part[found.start() : found.end()]
            base = start + found.start()
            ranges += [(base + run.start(), base + run.end()) for run in _COPY_RUN.finditer(piece)]
    return ranges


class _PlainScan(NamedTuple):
    """What the scan of a text with no copy drops and reads, as places of the shown text.

    :ivar marks: One byte per character: 1 where the scan drops it as a citation, a date or an
        ordinal, or where it is a word that makes a number an ordinal, else 0.
    :ivar words: The ranges it drops as the digits of a name or an identifier.
    :ivar numbers: The numbers that are left, in order and apart, without a digit glued to the
        word before it (``Q3``). One glued to a word after it stays, though the scan skips it
        unless the word is a currency: a unit that starts inside ``7 500km`` is no copy.
    """

    marks: bytearray
    words: list[tuple[int, int]]
    numbers: list[tuple[int, int]]


def _drop_marks(read: _Reading) -> _PlainScan:
    """Mark the characters of a text that a copy must leave as written.

    They are what the plain scan drops as a citation, a date or an ordinal, and the words that
    make a number an ordinal.

    The scan first takes out the underscore runs that the panel shows as emphasis and what it hides
    of links and images (see :func:`_take_out_marks`), and so does this function, so that a date
    that a run stood before (``_1. 2. 2027``, which a literal underscore would keep from being a
    date) is marked as the plain scan reads it.

    The scan drops what it drops in turn: the bare URLs, the citations, the ISO dates, the dotted
    dates (``_DROP_STEPS``, which ``_strip_answer`` runs as well). Each step here reads the text the
    step before it left, and an index map takes every character back to the one in ``text`` it came
    from, so a citation or a date that a URL cuts, or that an earlier date eats, is marked only as
    far as the plain scan drops it. A filler stands for the character where its match started.

    The steps then run as ``_strip_answer`` runs them: the digits of names and identifiers go (see
    :func:`_word_drops`), and last each ordinal (see :func:`_drop_ordinals`) is marked, its
    numbers and its word. Each is found on exactly the text the plain scan reads at that step, so
    the masked scan meets the same ordinals whatever the earlier steps took away: a name such as
    ``COVID-19`` takes the number of ``COVID-19. kroku`` with it, and no ordinal is marked there.
    The list markers stay in the text: a copy may mask their digits, and the caller breaks them
    off afterwards (see :func:`break_ranges`), whole, so nothing a copy leaves of one matters.

    Whether a number is an ordinal depends on the words after it, so a copy that masked them
    would change that. With each ordinal the plain scan accepts left as written (its numbers, its
    links and its word), the masked text carries the same ones, and the same decision on each.

    :param read: The text the copies are found in.
    :return: The marks, with the words and the numbers that the same steps find on the way.
    """
    text = read.text
    marks = bytearray(len(text))
    index = list(range(len(text)))
    text, index = _take_out_marks(text, index, _mark_cuts(read.written, every=read.every))
    for step in _DROP_STEPS:
        ranges = _step_ranges(step, read, text, index)
        if step.is_drop:
            _mark_spans(marks, index, ranges)
        text, index = _replace_mapped(text, index, ranges, step.filler)
    drops = _word_drops(text)
    words = [(index[start], index[end - 1] + 1) for start, end in drops]
    text, index = _replace_mapped(text, index, drops, _DROPPED)
    _mark_spans(marks, index, [found.span() for found in _ORDINAL.finditer(text)])
    # A number glued to a letter before it (``Q3``) is not read, whatever follows it.
    numbers = [
        (index[found.start()], index[found.end() - 1] + 1)
        for found in _NUMBER.finditer(text)
        if not _is_glued(text, found.start())
    ]
    return _PlainScan(marks, words, numbers)


def _mark_spans(marks: bytearray, index: list[int], spans: Iterable[tuple[int, int]]) -> None:
    """Mark the characters of the first text that the spans of a later text came from.

    :param marks: One byte per character of the first text, set to 1 where it is marked.
    :param index: For each character of the later text, the position it came from in the first.
    :param spans: ``(start, end)`` pairs in the later text.
    """
    for start, end in spans:
        for original in index[start:end]:
            marks[original] = 1


def _moved(ranges: Iterable[tuple[int, int]], index: list[int]) -> list[tuple[int, int]]:
    """Take ranges of the first text to where they are in a later one.

    :param ranges: ``(start, end)`` pairs in the first text.
    :param index: For each character of the later text, the position it came from in the first.
    :return: The same ranges in the later text, empty where nothing of one is left.
    """
    return [(bisect_left(index, start), bisect_left(index, end)) for start, end in ranges]


def _joined(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Put ranges in order and join those that overlap, without the empty ones.

    :param ranges: ``(start, end)`` pairs in one text.
    :return: The pairs that cover the same characters, in order and apart.
    """
    joined: list[tuple[int, int]] = []
    for start, end in sorted(each for each in ranges if each[0] < each[1]):
        if joined and start < joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    return joined


def _replace_ranges(text: str, ranges: list[tuple[int, int]], filler: str) -> str:
    """Replace ranges of a text by a filler.

    :param text: The text to change.
    :param ranges: ``(start, end)`` pairs in ``text``, in order and apart.
    :param filler: What stands in place of each range.
    :return: The new text.
    """
    pieces: list[str] = []
    position = 0
    for start, end in ranges:
        pieces += [text[position:start], filler]
        position = end
    pieces.append(text[position:])
    return "".join(pieces)


def _replace_mapped(
    text: str, index: list[int], ranges: list[tuple[int, int]], filler: str
) -> tuple[str, list[int]]:
    """Replace ranges of a text by a filler, and keep the map of each character to its origin.

    :param text: The text to change.
    :param index: For each character of ``text``, the position it came from in the first text.
    :param ranges: ``(start, end)`` pairs in ``text``, in order and apart.
    :param filler: What stands in place of each range.
    :return: The new text and its index; a filler character maps to where its range started.
    """
    origins: list[int] = []
    position = 0
    for start, end in ranges:
        origins += [*index[position:start], *[index[start]] * len(filler)]
        position = end
    origins += index[position:]
    return _replace_ranges(text, ranges, filler), origins


def _copy_prefixes(fields: Iterable[str], units: Collection[str]) -> set[str]:
    """Reduce fields to what a copy of each looks like in the shown text.

    A field counts as it is written, as code shows it, and with its references decoded, as text
    shows it. The cut dots go, and each run of whitespace becomes a space.

    :param fields: Free-text fields as the model was shown them.
    :param units: Those of them that are scale units.
    :return: The reduced fields that are names or units: at least 4 characters and a letter, or
        in a unit a currency sign.
    """
    shown = {
        (form, field in units)
        for field in fields
        for form in (field, _decode(field).text, _decode(field, every=True).text)
    }
    cut = {(" ".join(form.removesuffix(_CUT_MARK).split()), unit) for form, unit in shown}
    return {
        form
        for form, unit in cut
        if len(form) >= _COPY_MIN_LENGTH
        and any(char.isalpha() or (unit and unicodedata.category(char) == "Sc") for char in form)
    }


def _copy_pattern(prefixes: list[str], units: Collection[str]) -> re.Pattern[str]:
    """Build the pattern that finds copies, the longest of the given prefixes first.

    :param prefixes: Reduced fields, longest first (see :func:`_copy_prefixes`).
    :param units: Those of them that are scale units, which may follow a number.
    :return: A pattern whose match is a copy by the characters around it. Whether a number runs
        into it is for :func:`_find_copies` to tell.
    """
    # Neighbours of one kind share their boundary, so that a long list of names is searched fast.
    alternatives = "|".join(
        (_UNIT_BEFORE if of_scale else _COPY_BEFORE)
        + f"(?:{'|'.join(r'\s+'.join(map(re.escape, copy.split())) for copy in group)})"
        for of_scale, group in groupby(prefixes, key=lambda copy: copy in units)
    )
    return re.compile(f"{_WORD_BEFORE}(?:{alternatives}){_COPY_AFTER}")


def _find_copies(
    text: str, prefixes: list[str], units: Collection[str], numbers: list[tuple[int, int]]
) -> Iterator[re.Match[str]]:
    """Find the copies in a text, in order and apart.

    A match that starts inside a number is no copy: ``7 500 CZK`` holds the number 7 500 and not
    the unit ``500 CZK``, while ``7.25 500 CZK`` holds the number 7.25 and the unit.

    :param text: The shown text.
    :param prefixes: Reduced fields, longest first (see :func:`_copy_prefixes`).
    :param units: Those of them that are scale units.
    :param numbers: The numbers the plain scan leaves in the text (see :func:`_drop_marks`), so that
        the digits of a date or a name before a unit (``COVID-19 500 CZK``) do not count.
    :return: The matches.
    """
    pattern = _copy_pattern(prefixes, units)
    position = 0
    while match := pattern.search(text, position):
        before = bisect_left(numbers, (match.start(),)) - 1
        if before >= 0 and match.start() < numbers[before][1]:
            position = match.start() + 1
        else:
            yield match
            position = match.end()


def repeated_names(answer: str, names: Iterable[str], units: Collection[str] = ()) -> list[str]:
    """List the names that an answer repeats as a copy, matched as :func:`_mask_copies` does.

    :param answer: The model's final answer text.
    :param names: Names as the model was shown them; every name of the turn, whatever its
        kind, so that the longest copy covers an occurrence as it does when masking.
    :param units: Those of the names that are scale units.
    :return: The given names that have a copy in the answer, in the given order.
    """
    names = list(names)
    found = sorted(_copy_prefixes(names, units), key=len, reverse=True)
    if not found:
        return []
    read = _decode(strip_invisible(answer))
    numbers = _drop_marks(read).numbers if units else []
    copies = _find_copies(read.text, found, _copy_prefixes(units, units), numbers)
    matched = {" ".join(copy[0].split()) for copy in copies}
    return [name for name in names if _copy_prefixes([name], units) & matched]


@lru_cache(maxsize=32)
def _list_breaks(text: str) -> tuple[tuple[int, int], ...]:
    """Find the list markers to break off, or none when the reader cannot read the answer.

    The reader parses the answer with markdown-it, which raises a ``ValueError`` (a
    ``UnicodeError`` is one) on an answer the regular expressions never minded (a split surrogate
    pair, two lone surrogates in a Python string). The answer then has no structure and no marker
    is broken off, so every number at the start of a line is checked like a number anywhere, the
    ``1.``, ``2.`` and ``3.`` of a numbered list included: they are reported when the data does not
    hold them, where the check before the reader skipped them. Any other exception propagates and
    fails the turn, so that an answer never passes unchecked. A turn reads the same text several
    times, so the reading is kept for the last few texts: one parse, and one warning, for each
    distinct text.

    :param text: The answer, with the invisible characters already removed.
    :return: The ranges of the markers that are list numbering (see :func:`break_ranges`).
    """
    try:
        return tuple(break_ranges(text, _ORDINAL, _DATE_AT_MARKER))
    except ValueError as error:  # UnicodeError is a ValueError
        logger.warning(
            "assistant answer could not be read for list numbering, all its numbers are checked",
            extra={"event": "assistant_list_numbering_unread", "reason": type(error).__name__},
        )
        return ()


def _drop_dates(text: str) -> str:
    """Put a filler for each date of a text."""
    for date in (_DATE_ISO, _DATE_DOTTED):
        text = date.sub(_DROPPED, text)
    return text


def _drop_names(text: str, others: Iterable[tuple[int, int]] = ()) -> str:
    """Put a filler for the digits of names and for other ranges, then drop the Czech ordinals.

    :param text: The text, with its dates already taken out.
    :param others: The ranges to take out with the names.
    :return: The text that is scanned for numbers.
    """
    drops = _joined([*_word_drops(text), *others])
    return _drop_ordinals(_replace_ranges(text, drops, _DROPPED))


def _strip_answer(
    answer: str,
    copies: Iterable[str] = (),
    kept: Iterable[str] = (),
    units: Collection[str] = (),
    every: bool = False,
    listed: str | None = None,
    cites: bool = True,
) -> str:
    """Remove what is not a data point from an answer, before its numbers are scanned.

    The drops run in this order: first the characters that render as nothing (see
    :func:`~api.utils.invisible.strip_invisible`), so that none can hide a digit or
    split a number; then the character references are decoded (see :func:`_decode`); then the
    list markers (see :func:`break_ranges`), and with them what the panel hides of links and images
    (see :func:`_link_parts`); then bare URLs, citation-like brackets, dates, the digits of
    identifiers and names (see :func:`_word_drops`: a word that mixes letters and digits stays, only
    its digit tail goes, and a name such as ``COVID-19`` goes whole), and last
    Czech ordinals (one or two digits and a dot before a Czech word that follows an ordinal, see
    :func:`_drop_ordinals`). Invisible characters go before everything else so that no pattern is
    cut by one. What is a marker depends on the lines around it, which a later drop would change, so
    the markers are read once, on the text the panel is sent. Copies of the fields the model was
    shown are found in that same text (see :func:`_mask_copies`), as :func:`repeated_names` finds
    them, and the markers are broken off after that, at the places the masking moved them to, so a
    copy that holds a marker is still a copy. The underscore runs that the panel shows as emphasis
    (see
    :func:`_underscore_marks`), the brackets and targets of links and the images are found in the
    same text and taken out with a filler that joins nothing and makes no sign (see
    :func:`_mark_cuts`), so that ``__7000__`` and ``[7000](u)`` are read as 7000. URLs go next so
    that a digit in an address is never read; citations go
    before the words because ``[doc1]`` is a citation; dates and words go before the ordinals
    because those match on a number and a dot. A URL, a citation, a date, a name and a digit
    tail are each replaced by a filler that is not whitespace, so a hyphen right after one
    (``[1]-5``) is not read as a minus sign and the digits around it do not run together. A list
    marker is replaced by a line break, so that it joins nothing.

    :param answer: The model's final answer text.
    :param copies: The free-text fields whose digits are part of a copy.
    :param kept: Fields found like the copies but left as written (see :func:`_mask_copies`).
    :param units: Those of the copies and the kept fields that are scale units.
    :param every: Whether to decode the references too that are shown as they are written.
    :param listed: The text to find the list markers in, of the same length; the answer by default.
    :param cites: Whether a bracket of numbers is a citation.
    :return: The cleaned text.
    """
    written = strip_invisible(answer)
    read = _decode(written, every, cites)
    breaks = [(read.at(start), read.at(end)) for start, end in _list_breaks(listed or written)]
    cuts = _mark_cuts(written, every=every)
    text, index, words = _mask_copies(read, copies, kept, units)
    # The scan reads the text the panel shows, so the marks are taken out after the copies are
    # masked and before the breaks, which are mapped on the index that is left.
    text, index = _take_out_marks(text, index, cuts)
    text, index = _replace_mapped(text, index, _moved(breaks, index), _BREAK)
    for step in _DROP_STEPS:
        ranges = _step_ranges(step, read, text, index)
        text, index = _replace_mapped(text, index, ranges, step.filler)
    return _drop_names(text, _moved(words, index))


def _places(number: Decimal) -> int:
    """Count the decimals a number was written with.

    :param number: A number read from a text.
    :return: How many digits follow the decimal point, ``0`` for an integer.
    """
    exponent = number.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _shifted(value: Decimal, power: int) -> Decimal:
    """Multiply a value by a power of ten without rounding it, as ``scaleb`` does to 28 digits."""
    if not power:
        return value
    sign, digits, exponent = value.as_tuple()
    return Decimal((sign, digits, int(exponent) + power))


def _quantized(value: Decimal, places: int, rounding: str) -> Decimal:
    """Round a value to a number of decimals without any loss of digits.

    :param value: The value to round.
    :param places: How many decimals to keep.
    :param rounding: A :mod:`decimal` rounding mode.
    :return: The rounded value.
    """
    digits = max(len(value.as_tuple().digits), value.adjusted() + 1)
    context = Context(prec=digits + places + 2, rounding=rounding)
    return value.quantize(Decimal(1).scaleb(-places), context=context)


@lru_cache(maxsize=8)
def _log_too_many_quotes(text: str, reason: str) -> None:
    """Log that the blocks of a text are not read, once while the text is among the last few.

    :param text: The text, which is not logged.
    :param reason: What the record says.
    """
    logger.warning(
        "assistant text has too many quotes to read its blocks",
        extra={"event": "assistant_list_numbering_unread", "reason": reason},
    )


def _is_source(text: str) -> bool:
    """Tell whether a text can ground numbers: one with too many quotes to read cannot.

    :param text: The grounding text, with the invisible characters already removed.
    :return: Whether its quotes are under the limit. One over it is logged.
    """
    if not has_too_many_quotes(text):
        return True
    _log_too_many_quotes(text, "too_many_quotes_in_source")
    return False


class _Grounding:
    """The values a text collection states, and what a written number may round from."""

    def __init__(self, texts: Iterable[str], every: bool = False) -> None:
        """Read every number of every reading of every token in the texts.

        :param texts: The grounding texts, scanned after their invisible characters are
            removed, and their references, emphasis marks and signs are read (see
            :func:`_mark_cuts`), as the answer's text is, but without the address rule, so
            a run before a minus inside a URL keeps its sign. A text that writes ``_7000_``
            states 7000, and one text read the same way as an answer or as grounding grounds
            itself. One whose HTML may go on for the panel is read both ways, as an answer is
            (see :func:`_with_open_html`). One with too many quotes to read its blocks grounds
            nothing.
        :param every: Whether to decode the references too that are shown as they are written.
        """
        cleaned = (
            way
            for text in filter(_is_source, map(strip_invisible, texts))
            for way in dict.fromkeys((text, _with_open_html(text)))
        )
        unmarked = (
            _take_out_marks(
                read.text,
                list(range(len(read.text))),
                _mark_cuts(read.written, address_rule=False, every=every),
            )[0]
            for read in (_decode(text, every) for text in cleaned)
        )
        self._values = {
            _shifted(number, power)
            for text in unmarked
            for token in _scan_numbers(text)
            for each in (token, *token.parts)
            for power in {0, each.power}
            for reading in each.readings
            for number in reading
        }
        self._by_places: dict[tuple[int, int], set[Decimal]] = {}

    def covers(self, number: Decimal, power: int = 0) -> bool:
        """Tell whether some grounding value rounds or truncates to the number.

        :param number: A number from the answer; the decimals it was written with
            decide how coarsely the grounding values are compared.
        :param power: The power of ten the number is written in: 3 for the 250 of ``250k``. A zero
            has none, because every small value rounds to zero thousand.
        :return: True when a value, quantized to those decimals, equals the number
            under round-half-up or under truncation.
        """
        places = _places(number)
        power = power if number else 0
        if (places, power) not in self._by_places:
            self._by_places[places, power] = {
                _quantized(_shifted(value, -power), places, rounding)
                for value in self._values
                for rounding in (ROUND_HALF_UP, ROUND_DOWN)
            }
        return number in self._by_places[places, power]

    def _holds(self, token: _Token) -> bool:
        """Tell whether the texts hold every number of some reading of a token."""
        return any(
            all(self.covers(number, power) for number in reading)
            for power in {0, token.power}
            for reading in token.readings
        )

    def missing(self, token: _Token) -> list[str]:
        """List what no text supports of a number of the answer.

        :param token: The number.
        :return: Nothing when some reading of it is grounded, else the number as written. Of
            ``gpt-4 128 000`` only the 4 is missing when the texts hold 128 000.
        """
        if self._holds(token):
            return []
        if token.parts and self._holds(token.parts[-1]):
            return [part.written for part in token.parts if not self._holds(part)]
        return [token.written]


# Stands for the ``&`` of a reference that is read as written: a sign as well, but it starts none.
_WRITTEN_AMPERSAND = "\uff06"


def _with_open_html(text: str) -> str:
    """Write a text so that no reference is decoded from an open block of HTML on.

    markdown-it may end a block of HTML before the panel does, and the panel shows a reference in
    one as it is written: ``&#55;000`` holds 55 and 000 there, and ``57. &#x6c;istopadu`` a 57 that
    is no ordinal.

    :param text: The answer, with the invisible characters already removed.
    :return: A text of the same length, or the text itself when it has no such block or reference.
    """
    if "&" not in text:
        return text
    start = open_html_start(text)
    after = REFERENCE.sub(lambda found: _WRITTEN_AMPERSAND + found[0][1:], text[start:])
    return text[:start] + after


def _ways_to_read(written: str) -> Iterator[tuple[str, bool, str]]:
    """List the ways to read an answer, each of which may report a number.

    :param written: The answer, with the invisible characters already removed.
    :return: The answer, whether to decode the references too that are shown as they are written,
        and what stands for the end of the label of a definition.
    """
    colons = _COLONS[: 1 + bool(definition_labels(written))]
    for text in dict.fromkeys((written, _with_open_html(written))):
        first, second = _decode(text), _decode(text, True)
        differ = first.text != second.text or first.links != second.links
        yield from product((text,), (False, True)[: 1 + differ], colons)


@lru_cache(maxsize=8)
def _every_number(text: str) -> tuple[str, ...]:
    """List every number of an answer whose quotes cost too much to read its blocks.

    What is a link, a list, a citation or code there is not known, so nothing is left out for being
    one, and no source is asked. The stars and underscores are taken out in two ways, so that they
    neither join two numbers (``5*6``) nor part one (``7**0**0``), and the bare addresses in one, as
    an address joined to a number would hide it. A number that only one of these ways makes (56) is
    listed too. Each text is also read with the dates, names and ordinals taken out, as
    :func:`_strip_answer` does, because a number beside one is another number without it: the 12 of
    ``1. 2. 2027.12`` is a part of 2027.12 while the date stands.

    :param text: The answer, with the invisible characters already removed.
    :return: The numbers of the text and of the text with its references decoded, each once.
    """
    _log_too_many_quotes(text, "too_many_quotes")
    readings = (text, _decode(text).text, _decode(text, True).text)
    texts: dict[str, None] = {}
    for shown, addresses, filler in product(dict.fromkeys(readings), (False, True), (_DROPPED, "")):
        plain = _BARE_URL.sub(_DROPPED, shown) if addresses else shown
        whole = _EMPHASIS_MARKS.sub(filler, plain)
        texts.update(dict.fromkeys((whole, _drop_names(_drop_dates(whole)))))
    spellings = (
        number for each in texts for token in _scan_numbers(each) for number in token.spellings
    )
    return tuple(dict.fromkeys(spellings))


def find_ungrounded_numbers(
    answer: str,
    grounding_texts: list[str],
    *,
    copies: Iterable[str] = (),
    kept: Iterable[str] = (),
    units: Iterable[str] = (),
    cites: bool = True,
) -> list[str]:
    """Return the numbers in the answer that no grounding text supports.

    Before scanning, the answer and every grounding text lose the characters that render as
    nothing (see :func:`~api.utils.invisible.strip_invisible`): a bidirectional override
    cannot hide a number, a zero-width space cannot split one, and a soft hyphen inside a
    source number does not stop it grounding. A character reference is then read as the panel shows
    it, ``&#55;000`` as 7000 (see :func:`_decode`). An answer that shows a reference as it is
    written, in code for example, is also read with every reference decoded, and what either
    reading reports is reported: the parser here and the one of the panel read some odd shapes
    differently, and a reference that only the panel decodes would hide its number. The cost is a
    warning about a number that code writes as a reference. From a block of HTML on that may not
    have ended for the panel, the references are read as written too (see
    :func:`_with_open_html`). An answer with a link is read again for
    the same reason where the two may see other paragraphs (see :func:`_how_links_read`), and one
    that may define a label once more as if it defined none. The answer then loses the
    brackets and targets of links and whole images, neither of which the panel shows, but no
    ``](7000)`` that ends no link, which is text (see :func:`_link_parts`); bare URLs, citation-like
    brackets (see :func:`strip_citations`), dates, the dot- or comma-joined digit tail of an
    identifier (``v1.2.3``, ``Qwen3,5``), names that start with a capital of any script before a
    hyphen and digits (``COVID-19``, but not a currency such as ``EUR-5`` or the unit of the number
    before it, as in ``5 MW-7``; see :func:`_word_drops`), list numbering and Czech ordinals; the
    order is in ``_strip_answer``. An ordinal is one or two digits and a dot before one of the Czech words that
    follow an ordinal (``Ve 2. kroku``, ``5. listopadu``; see ``_ORDINAL_WORDS`` and
    ``_ORDINAL_ABBREVIATIONS``), or each number of a run (``11. a 12. hodnota``); the same number
    before any other word (``57. million``, ``12. units``) is checked. List numbering is what the
    chat panel shows as such (see
    :mod:`api.assistant.agent.list_numbering`): an item of a list after the first when it is written
    with 1, with its place in the list or with the number of the item before it, the first item when
    it is 1 or goes on from an earlier list, and the number a title starts with. Any other number
    the panel shows is checked like a number anywhere, an opening above 1 and a joined line
    (``3.`` under a line of text) among them. A number is then a digit run, with a sign when a
    minus opens the text or follows anything that ends no number and no word (whitespace, an opening
    bracket, a separator, an operator, a run that opens emphasis; see :func:`_is_signed`), and
    never one that sits next to a letter or an underscore, so a number glued to a unit
    (``8mm``, ``5 000km``, ``12.5m2``) is not checked. The name of a currency
    (``_CURRENCY_NAMES``) and a mark of size (``_SIZES``) are the exceptions: ``CZK5 000`` is 5 000,
    ``5000CZK`` is 5000, and ``250k`` is grounded by 250 and by 250 000.
    A superscript or subscript digit, a fraction, a digit in a circle and a raised or lowered letter
    are no letters beside a number, on either side: ``100\u00b2`` is 100, ``7000\u00b9 CZK`` 7000
    and ``10\u207b\u2075`` 10, while ``m\u00b2`` and ``H\u2082O`` hold no number. A raised ordinal
    ending is part of the word, as ``th`` is, and a name or a date stays one beside these marks
    (``COVID-19\u00b2``, ``\u00b92027-05-17``). A fraction right after a whole number belongs to
    it: ``5\u00bd`` is 5.5 and ``1 000\u00bd`` 1000.5, and a third, a sixth, a seventh or a
    ninth is read with two decimals. A fraction that stands alone is no number (``x \u00bc 0.26``
    reads 0.26, ``5 \u00bd`` reads 5).
    A minus is a hyphen, U+2212 or a dash that looks like one (``_MINUS_SIGNS``), and one currency,
    a sign or a name, may stand between it and the digit (see :func:`_number_after`). The name of a
    currency is read as a currency sign is: ``K\u010d-5`` is -5 and ``5 K\u010d-7 K\u010d`` a range.
    An underscore run that the chat panel can
    show as emphasis is no such underscore: a run with a digit right after it (or a minus sign
    and a digit) that CommonMark's flanking rules let open emphasis, or with a digit right before
    it that they let close it, is taken out with a filler that joins nothing and makes no sign
    (see :func:`_mark_cuts`), so ``__7000__`` and ``_7000_`` are the number 7000 and
    ``_-5_`` is -5. No pairing and no parsing decide which run goes, so an underscore the panel
    prints as it is (``_7000``, ``7000_``) goes too, and a run inside a word (``a_1``,
    ``foo_7000_bar``) stays.
    The reading never leaves a number glued to an underscore that the panel hides, and taking a
    run out never joins text or makes a sign, apart from a run between a sign and its digit
    (``1._7x``, ``[4, 12_ 48]`` and ``_20_-40`` read as they did with the run in, or with more
    numbers). A number the panel shows across a mark is read in pieces (``x 3._93_`` shows 3.93 and
    reads 3 and 93). A closing run after a dot stays (``__7.__ listopadu`` reports 7). The digit
    class of the patterns matches every Unicode decimal digit, full-width ones included, and stays
    that way because the patterns also rely on Unicode word characters: a full-width digit is a
    number like an ASCII one. Thousands may be grouped with spaces (``1 000``), commas
    (``1,234.56``) or dots with a decimal comma (``1.000,50``). A token is read every way it can be,
    and is grounded when one reading has all its numbers grounded: ``14,19`` is 14.19 or 14 and 19,
    ``1,234`` is 1234 or 1 and 234, ``1.234`` is 1.234 or 1234, ``12.345.678`` is only 12345678,
    ``6,8.75,11`` is three numbers, and ``100 200 300`` is one number or three. A group of exactly
    three digits that starts with zero (``5,000,000``, ``5 000``) is a thousands group and never a
    list member, but ``5,000`` still passes when the data holds 5, because a comma before three
    digits may be a decimal comma. ``1.422,7`` is one number with dot-grouped thousands and a
    decimal comma, never a list of two, unless a dot or a comma and a digit follow it
    (``(1.500,2.500)``, ``(1.884,90,12.1)`` are lists).

    A token that fits no reading (``1,000,5``, ``5.5,000``, ``0.000.000``) is reported
    as written, even when the grounding holds the same text.

    A number written with ``d`` decimals is grounded when some number in the grounding
    texts, quantized to ``d`` decimals, equals it under round-half-up or under
    truncation: the data says ``14.1923076923``, so ``14.19``, ``14.2`` and ``14`` are
    grounded and ``15`` is not. Percentages are compared as written: ``0.2`` does not
    ground ``20 %``. Known limits: unless ``cites`` is false, a square-bracketed group of bare
    integers, or of integers each labelled with a source word, is read as a citation and
    skipped, so a fuzzy number written ``[6, 8, 11]`` is not checked.

    Other known limits: a number spelled as a word is not checked; the check matches a
    bag of numbers, so a grounded number attached to the wrong quantity passes; a
    citation written outside square brackets (``(Source 3)``) is not seen by
    :func:`check_citations`; a number written inside a bare URL is never checked, though the panel
    shows it: the plain scan drops the URL up to the next whitespace, so a number there goes into no
    list; a link reference definition (``[r]: 7000``) is read as text, though the panel hides it; a
    one- or two-digit number written right before one of the Czech words of ``_ORDINAL_WORDS``
    or ``_ORDINAL_ABBREVIATIONS`` is read as an ordinal and not checked, in an answer in any
    language.

    ``copies`` lists the names and the scale units the model was shown (of the projects and of the
    experts, as the data blocks write them): an answer that repeats one verbatim, as a whole word
    sequence and in the same case, is not scanned for the digits inside it (see :func:`_mask_copies`
    for what counts as a repeat and as a name; a unit is read by the same rules, except that it may
    follow a number and a space, and that a currency sign does for its letter). The caller decides
    what to say about those digits: the assistant service reports them on a line of their own, so a
    name written as a claim (a project called ``is 7351``) hides nothing, and only when a name the
    answer repeats holds the number (see :func:`numbers_in` and :func:`repeated_names`), so that a
    number beside a name that the name does not hold stays ungrounded, whatever a copy changes
    around it. A copy grounds nothing: the same number written anywhere else in the answer is
    checked as usual. A masked copy becomes a filler like any other dropped token, so a minus right
    after it is not read as a sign.

    :param answer: The model's final answer text.
    :param grounding_texts: Everything the answer may legitimately quote: the source
        registry's chunk texts, the structured values of the project data (result and
        opinion values, scale bounds, counts), the user's question and the user's own
        earlier turns, and the pinned numbers. Never the free text of a project (name,
        description, unit, expert names, positions), never earlier answers, and never the
        system prompt, whose citation example would ground a digit.
    :param copies: The names the model was shown, as written in the data blocks: the names of
        the projects and of the experts, and the scale units. Never the description or a
        position, and never part of the grounding.
    :param kept: Names found like the copies, among them and longest first, but whose digits
        stay in the scan. They tell a caller which copy covers an occurrence.
    :param units: Those of the copies and the kept names that are scale units.
    :param cites: Whether a bracket of numbers is a citation. When it is not, as in a text whose
        citations were taken out, the numbers in it are checked.
    :return: Each ungrounded number as written in the answer, sign included, once, in
        order of first appearance, those that only a later reading holds last.
        Every number of an answer with too many quotes to read its blocks, whatever the sources and
        the copies hold (see :func:`_every_number`).
    """
    copies, kept, units = list(copies), list(kept), list(units)
    written = strip_invisible(answer)
    # The loop below reads the answer with its definitions and as if it had none, and the quotes that
    # one of them has may stand in a block of HTML in the other.
    if any(has_too_many_quotes(written.replace("]:", colon)) for colon in _COLONS):
        return list(_every_number(written))
    ungrounded: dict[str, None] = {}
    for shown, every, colon in _ways_to_read(written):
        # With another mark for its colon a definition is text. The lists stay as they were.
        text = shown.replace("]:", colon)
        masked, found, of_scale = (
            [each.replace("]:", colon) for each in fields] for fields in (copies, kept, units)
        )
        grounds = (strip_invisible(each).replace("]:", colon) for each in grounding_texts)
        grounding = _Grounding(grounds, every)
        stripped = _strip_answer(text, masked, found, of_scale, every, written, cites)
        for token in _scan_numbers(stripped):
            ungrounded.update(dict.fromkeys(grounding.missing(token)))
    return list(ungrounded)


def numbers_in(names: Iterable[str], cites: bool = True) -> set[str]:
    """Read the numbers that names hold, each name on its own, with the answer's drops.

    A name goes through the answer's reading, underscore marks included, because the answer holds
    it as a copy and the copy is read as the answer's text is read: a name such as ``_Budget 2027_``
    holds 2027 here as it does where the answer repeats it.

    :param names: Names as the model was shown them.
    :param cites: Whether a bracket of numbers is a citation, as in the answer.
    :return: The numbers the scan finds in them, as written.
    """
    return {
        spelling
        for name in names
        for token in _scan_numbers(_strip_answer(name, cites=cites))
        for spelling in token.spellings
    }


@dataclass(frozen=True)
class NumberCheck:
    """What the number check found in one answer, with no number in two lists.

    A number that several kinds of copy hold is in the list of the first of them, in the order
    of the fields.

    :ivar ungrounded: The numbers no grounding text supports and no copy explains.
    :ivar project_name: The numbers whose every unsupported occurrence lies inside a copy of a
        name or a unit, at least one of them a copy of a project name, and that a project name
        the answer repeats holds.
    :ivar expert_name: The same for the expert names, where no occurrence needs a project name.
    :ivar scale_unit: The numbers whose every unsupported occurrence lies inside a copy of a
        scale unit, and that a unit the answer repeats holds.
    """

    ungrounded: list[str]
    project_name: list[str]
    expert_name: list[str]
    scale_unit: list[str]

    def merge(self, other: "NumberCheck") -> "NumberCheck":
        """Join the checks of two readings of one answer into one.

        A number that is ungrounded in either reading is ungrounded, and so in no other list; a
        number that the readings put in two lists is in the first of them, in the order of the
        fields.

        :param other: The check of the second reading.
        :return: The union of both, each number in one list, first appearance first.
        """
        placed: set[str] = set()
        merged: list[list[str]] = []
        for mine, theirs in (
            (self.ungrounded, other.ungrounded),
            (self.project_name, other.project_name),
            (self.expert_name, other.expert_name),
            (self.scale_unit, other.scale_unit),
        ):
            merged.append([n for n in dict.fromkeys([*mine, *theirs]) if n not in placed])
            placed.update(merged[-1])
        return NumberCheck(*merged)
