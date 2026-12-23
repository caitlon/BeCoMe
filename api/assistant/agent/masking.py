"""Who took part in an assistant turn, and how their names and positions are hidden.

A :class:`TurnRoster` collects the experts of every opinions list the turn fetched and
gives each one a label, ``Expert 1``, ``Expert 2`` and so on, in order of first
appearance. :func:`mask_participants` then replaces, in any text, what names a participant
with that label, and what names a participant's position with ``[position of Expert 1]``.
The labels are the ones the opinions block carries (see
:func:`~api.assistant.agent.tools.render_opinions`), so a trace and the block agree on who
is who.

The match is built to over-mask rather than to miss. A name is found as the whole name and
as each of its words, in the Czech cases a word takes (Nováková, Novákové, Novákovou),
with or without diacritics (Novak). The whole name, and any word of it of five letters or
more, is found in any case of its first letter, so "co řekl jan novák" is masked. A shorter
word keeps the case it was written in, so ``Will`` is found and the verb ``will`` is not. A
word is found only as a whole, so ``Eva`` is not found in ``evaluation``. A position is found
in any case, as a whole phrase only, never word by word, so ``Officer`` stays in ordinary
text when the position is ``Dam Safety Officer``. A position of fewer than four word characters
with no lower-case letter (IT, HR, C#) is found only as written, and one of a single character
(n, 5) is not searched for. Typos, diminutives and the forms that change a word's stem
(Kupka, Kupce) are not found. A name inside an e-mail address is found word by word, and a word
of fewer than five letters is found only with the capital it was stored with, so
``jana.novakova@example.com`` becomes ``jana.Expert 1@example.com``; the address is not masked
as a whole.

A name or a position that a block shows cut with dots is also found in that cut form, with and
without the dots, as a whole phrase. A stranger's cut name is also searched word by word, like a
name: the words before the cut, and the last word as the block shows it when it has four letters
or more, even if the cut fell inside it. A roster registers at most 100 participants. Past that
an expert is still masked wherever a block shows the name in a row, but the name is not searched
for anywhere else in the text.

A trace reads a string as the chat panel shows it (see
:func:`~api.assistant.agent.character_references.as_shown`). So a position is registered both as
stored and as shown, and a row head is read as shown. :func:`mask_as_shown` searches several
readings of a string, which differ in where a name may end, and hides what any of them finds.
"""

import re
import threading
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import groupby
from typing import Protocol

from api.assistant.agent.character_references import as_shown, find_references
from api.assistant.agent.prompt import clean_text
from api.utils.invisible import strip_invisible

# The longest an expert's name and the longest position are in a data block, in characters.
# Fifty rows must stay small in a 16k-token window, so a position is cut as tight as a name.
EXPERT_LIMIT = 60
POSITION_LIMIT = 60
# A name or a position is matched whole, so it is cleaned but never cut for matching.
_MATCH_LIMIT = 10_000

# The two pieces of an opinion row that stand around the row's head, written once so that
# the renderer and the roster find the same rows.
ROW_MARK = "- "
ROW_HEAD_END = ": "
# What stands around the position in a row head, written once for the same reason.
POSITION_OPEN = " ("
POSITION_CLOSE = ")"


class Expert(Protocol):
    """What the roster reads of an opinion: the expert's name and position."""

    @property
    def expert_name(self) -> str:
        """The expert's name as the API gave it."""
        ...

    @property
    def position(self) -> str:
        """The expert's position as the API gave it."""
        ...


EXPERT_LABEL = re.compile(r"Expert \d+")


def expert_label(number: int) -> str:
    """Write the label of the number-th participant.

    :param number: The participant's number, from 1.
    :return: ``Expert <number>``.
    """
    return f"Expert {number}"


def opinion_head(opinion: Expert) -> str:
    """Write what stands between ``- `` and ``: `` in an opinion row.

    The renderer and the roster both call this, so the row a block holds and the row the
    roster looks for cannot drift apart.

    :param opinion: The opinion.
    :return: The expert's name and, in parentheses, the position when there is one; each
        cleaned and cut to its limit.
    """
    name = clean_text(opinion.expert_name, EXPERT_LIMIT)
    position = clean_text(opinion.position, POSITION_LIMIT)
    return f"{name}{POSITION_OPEN}{position}{POSITION_CLOSE}" if position else name


def _looks_cut(text: str, limit: int) -> bool:
    """Whether a name or position out of a block looks cut to the limit, with dots at its end."""
    return text.endswith("...") and len(text) > limit // 2


def split_head(head: str) -> tuple[str, str]:
    """Split a row head into the name and the position, as :func:`opinion_head` wrote them.

    The split is at the first opening bracket, because a name cannot hold one while a position
    can: ``Chairman (deputy)``. That relies on ``validate_name_format`` in ``api/schemas/auth.py``
    keeping brackets out of names (letters, spaces, hyphens and apostrophes only).

    :param head: What stands between ``- `` and ``: `` in an opinion row.
    :return: The name and the position; the position is empty when the head has none.
    """
    if head.endswith(POSITION_CLOSE):
        cut = head.find(POSITION_OPEN, 0, len(head) - len(POSITION_CLOSE))
        if cut > 0:
            return head[:cut], head[cut + len(POSITION_OPEN) : -len(POSITION_CLOSE)]
    return head, ""


# Letters that differ only by a diacritic count as one when a name is matched, so that a
# name typed without diacritics is still found.
_ACCENT_GROUPS = ("aá", "cč", "dď", "eéě", "ií", "nň", "oó", "rř", "sš", "tť", "uúů", "yý", "zž")
_GROUP_OF = {char: group for group in _ACCENT_GROUPS for char in group}

_VOWELS = frozenset("aeěiíouyýáéůúó")
# What a Czech word takes after its stem. One or two letters for the singular cases and longer
# ones for the plural, for the possessive forms of a surname built with -ov- and the -uv form
# (u with a ring), and for the adjective declensions: the hard one (-y, as in Novotny) and the
# soft one (-i with an acute accent, as in Krejci or Jiri). A feminine surname in -ova takes
# the plain cases. The words themselves are in the table of test_masking.py.
# fmt: off
_ENDINGS = frozenset([
    "a", "e", "ě", "i", "í", "o", "u", "y", "ý", "á", "é", "ou", "em", "ovi", "ům", "ách", "ech",
    "ích", "ami", "ové", "ových", "ovým", "ého", "ému", "ém", "ým", "ými", "ovou", "ová", "ího",
    "ímu", "ův", "ovo", "ovu", "ovy", "ovými", "ím", "ých", "ími",
])
# fmt: on
# A word that ends so loses the e before an ending: Marek takes Marka, Pavel takes Pavla.
_DROPS_E = frozenset(("ek", "ec", "el", "ěk"))
# Dropping a final vowel from a shorter word leaves too little to match on (Li, Xu).
_MIN_DECLINED = 3

_WORD_START = r"(?<!\w)"
# Whitespace, the hyphen and the other dashes that a double surname may join its parts with.
_NAME_SEPARATOR = re.compile(r"[\s\-\u2010-\u2015\u2212]+")
# A part of a name is searched for only with this many letters or digits, and a position of
# four or more word characters only if one of its words has this many. A shorter part is a
# symbol or an escape such as the backslash and n of a line break, and replacing it would tear
# a text apart.
_MIN_NAME_PART = 2
# The last word of a cut name is searched for alone only with this many letters: a word cut
# mid-word to fewer (The, of Theodorakis) would hit ordinary words.
_MIN_CUT_WORD = 4
# A word of a name this long is found in any case of its first letter. A shorter one, which
# may be an ordinary word (Will, Eva), keeps the case it was written in.
_MIN_LOOSE_CASE = 5
# An acronym is a position with fewer word characters than this and no lower-case letter, such
# as IT, HR, CTO or C#. It is matched only as written, with no ending: in any case it would
# rewrite the words it, hra and pro. A short position with lower-case letters (Sef, Boss) is a
# word, and is matched in any case with endings. A position of fewer than _MIN_POSITION
# characters (n, 5) is not searched for, as it would tear escapes and numbers out of a text.
_MIN_LOOSE_POSITION = 4
_MIN_POSITION = 2
# The most participants a roster registers, whether fetched or met as an unknown row. The
# pattern grows with them: 100 experts take about half a second to build, 300 take 14 seconds.
_MAX_REGISTERED = 100
# A label or a position placeholder already in a text. It is passed over, so that a participant
# named Expert, or Position, cannot rewrite the labels an earlier step put there.
_PLACEHOLDER = r"(?<!\w)Expert \d+(?!\w)|\[position(?: of Expert \d+)?\]"


# Characters that print nothing and that copy-pasting from a document leaves inside names, and
# the curly apostrophes (U+2019, U+02BC) that stand for the plain one.
_FOLDED: dict[int, str | None] = {
    **dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff")),
    **dict.fromkeys(map(ord, "\u2019\u02bc"), "'"),
}


def _comparable(text: str) -> str:
    """Write a text in the form names are compared in.

    Composed and combining accents become one character (``á``), full-width and other
    compatibility forms become plain letters, invisible characters are dropped and typographic
    apostrophes become the plain one, so a name matches however it was typed or pasted.
    """
    if text.isascii():
        return text
    return unicodedata.normalize("NFKC", text).translate(_FOLDED)


# The Unicode categories of a letter. Lm is left out: a modifier letter stands beside letters,
# and PDF text can hold one on its own, such as the caron U+02C7.
_LETTER_CATEGORIES = frozenset(("Lu", "Ll", "Lt", "Lo"))
# Greek letters in a row that make a word. A shorter run without an acute accent is read as a
# symbol of the method or of a formula.
_MIN_GREEK_WORD = 5


def other_script_letters(text: str) -> set[str]:
    """Collect the letters of a text that are not Latin, in the form names are compared in.

    :param text: Any text.
    :return: The letters.
    """
    if text.isascii():
        return set()
    return {
        char
        for char in set(_comparable(text))
        if unicodedata.category(char) in _LETTER_CATEGORIES
        and not unicodedata.name(char, "").startswith("LATIN ")
    }


def _is_greek_word(run: str) -> bool:
    """Whether a run of Greek letters is a word: a long one, or one with an acute accent."""
    return len(run) >= _MIN_GREEK_WORD or "\u0301" in unicodedata.normalize("NFD", run)


def read_as_shown(text: str) -> str:
    """Write a text as the panel shows it, in the form names are compared in.

    :param text: Any text.
    :return: The text with its references decoded (see
        :func:`~api.assistant.agent.character_references.as_shown`), then folded as
        :func:`_comparable` folds it.
    """
    return _comparable(as_shown(text))


# Marks for the places where a name may end or begin although a letter stands there. They are
# noncharacters, which neither ``\w`` nor ``\s`` matches. A sign that folds into letters or digits
# stands between two ``_SIGN``, what draws nothing is ``_INVISIBLE``, what any other reference
# decodes to stands between two ``_EDGE``, underscores at the edge of a word between two
# ``_EMPHASIS``, and ``_ESCAPE`` follows an escaped character before a word.
_SIGN = "\ufdd0"
_INVISIBLE = "\ufdd1"
_EDGE = "\ufdd2"
_EMPHASIS = "\ufdd3"
_ESCAPE = "\ufdd4"
_MARKS = (_SIGN, _INVISIBLE, _EDGE, _EMPHASIS, _ESCAPE)
_MARK = re.compile(f"[{''.join(_MARKS)}]")
# Inside a word, as in ``assistant_turn``, markdown reads no emphasis.
_OUTER_UNDERSCORES = re.compile(r"(?<!\w)_+|_+(?!\w)")
# What :func:`_comparable` drops. It stays until then, so that it keeps an accent from composing.
_DROPPED = "".join(chr(code) for code, folded in _FOLDED.items() if folded is None)
_UNSEEN = re.compile(f"[{_INVISIBLE}{_DROPPED}]")
# A line break, a tab or a no-break space as a repr writes it, before a word: its last letter
# would join that word. The match starts only where a run of backslashes does, which keeps it
# linear.
_ESCAPED = re.compile(
    rf"(?<!\\)\\+(?:[nrt]|x[0-9a-f]{{2}}|u[0-9a-f]{{4}})(?=[{''.join(_MARKS)}{_DROPPED}]*\w)"
)
# What may be a character reference, with what draws nothing inside it.
_MARKED_REFERENCE = re.compile(f"&{_UNSEEN.pattern}*(?:[#0-9A-Za-z]{_UNSEEN.pattern}*){{1,32}};")
# The readings of a marked text, each the marks that stay in it. ``_AS_WRITTEN`` is how a text is
# read with each reference left as it is; only it and its parted forms keep an accent after a mark.
_AS_WRITTEN = _INVISIBLE + _EDGE
_UNPARTED = ("", _SIGN, _SIGN + _INVISIBLE, _AS_WRITTEN, _SIGN + _INVISIBLE + _EDGE)
# Emphasis and escapes are parted from a word in readings of their own: a position may hold
# underscores, or a typed backslash and n.
_PARTED = ("", _EMPHASIS, _ESCAPE, _EMPHASIS + _ESCAPE)
_READINGS = tuple(kept + parted for parted in _PARTED for kept in _UNPARTED)
_WITH_ACCENTS = frozenset(_AS_WRITTEN + parted for parted in _PARTED)


def _as_drawn(char: str) -> str:
    """Write a raw character as the panel draws it, with a mark for one that draws nothing."""
    if char in _DROPPED:
        return char
    return _INVISIBLE if _MARK.match(char) else strip_invisible(char) or _INVISIBLE


def _decoded_between_edges(match: re.Match[str]) -> str:
    """Decode a match of ``_MARKED_REFERENCE``; what is no reference stays."""
    found = find_references(_UNSEEN.sub("", match.group(0)), every=True)
    if not found:
        return match.group(0)
    shown = strip_invisible(found[0].shown)
    return f"{_EDGE}{shown}{_EDGE}" if shown else _INVISIBLE


def _set_apart(char: str) -> str:
    """Mark a sign that folds into letters or digits, such as the trade mark sign."""
    category = unicodedata.category(char)
    if category in _LETTER_CATEGORIES or category == "Nd" or category.startswith("M"):
        return char
    folded = unicodedata.normalize("NFKC", char)
    return f"{_SIGN}{folded}{_SIGN}" if folded != char and re.search(r"\w", folded) else char


def _marked(text: str) -> str:
    """Write a text as the panel shows it, in the compared form, with marks where a name may end.

    :param text: Any text.
    :return: The text decoded as :func:`read_as_shown` decodes it, with marks. An accent that
        follows a mark stays apart from the letter before it.
    """
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    drawn = {ord(char): _as_drawn(char) for char in set(unified)}
    decoded = _MARKED_REFERENCE.sub(_decoded_between_edges, unified.translate(drawn))
    signs = {ord(char): _set_apart(char) for char in set(decoded)}
    # The escapes go first: an underscore right after one is at the edge of its word.
    escaped = _ESCAPED.sub(rf"\g<0>{_ESCAPE}", decoded.translate(signs))
    apart = _OUTER_UNDERSCORES.sub(rf"{_EMPHASIS}\g<0>{_EMPHASIS}", escaped)
    return _comparable(apart)


def holds_other_script(text: str) -> bool:
    """Whether a text holds writing in which the mask would not find a stored name.

    Not covered: a name respelled in Latin letters (Benesh), a short Greek run without an acute
    accent and a letter newer than Python's Unicode data.

    :param text: Any text.
    :return: True for a letter that is neither Latin nor Greek, and for a Greek word.
    """
    letters = other_script_letters(text)
    greek = {char for char in letters if unicodedata.name(char, "").startswith("GREEK ")}
    if letters - greek:
        return True
    if not greek:
        return False
    runs = groupby(_comparable(text), greek.__contains__)
    return any(is_greek and _is_greek_word("".join(run)) for is_greek, run in runs)


def _is_word_char(char: str) -> bool:
    """Whether the character is one that ``\\w`` matches."""
    return char.isalnum() or char == "_"


def _split_edges(word: str) -> tuple[str, str, str]:
    """Split a word into its leading non-word characters, its core and its trailing ones."""
    start = 0
    while start < len(word) and not _is_word_char(word[start]):
        start += 1
    end = len(word)
    while end > start and not _is_word_char(word[end - 1]):
        end -= 1
    return word[:start], word[start:end], word[end:]


def _bounded(char: str) -> bool:
    """Whether a name that starts or ends with this character must stand as a whole word.

    A letter with a case, or a digit, is part of a word. A character of a script that does
    not separate words, or a symbol, is not, so a name written in one is found inside a run
    of text.
    """
    return char.isdigit() or char.lower() != char.upper()


def _letter(char: str, *, exact_case: bool) -> str:
    """Write a pattern for one character, with its diacritic variants.

    :param char: The character.
    :param exact_case: Whether the pattern keeps the character's case; otherwise it is
        lower case, for a part of the pattern that is matched ignoring case.
    :return: A character class, or the escaped character when it has no variants.
    """
    group = _GROUP_OF.get(char.lower())
    if group is None:
        return re.escape(char)
    return f"[{group.upper() if exact_case and char.isupper() else group}]"


def _letters(text: str) -> str:
    """Write a pattern for a run of characters, ignoring case and diacritics."""
    return "".join(_letter(char, exact_case=False) for char in text)


def _trie(endings: Iterable[str]) -> str:
    """Write one pattern for a set of endings, sharing the letters they begin with.

    A pattern per ending, repeated for every word of every participant, is what makes the
    whole pattern slow to build and to run.

    :param endings: The endings; an empty one means the others are optional.
    :return: The pattern, or an empty string when there is no ending but the empty one.
    """
    branches: dict[str, set[str]] = {}
    for ending in endings:
        if ending:
            branches.setdefault(_letter(ending[0], exact_case=False), set()).add(ending[1:])
    if not branches:
        return ""
    body = "|".join(head + _trie(rest) for head, rest in sorted(branches.items()))
    return f"(?:{body})" + ("?" if "" in set(endings) else "")


_ENDING_PATTERN = _trie(_ENDINGS)


def _declined(stem: str, *, head_exact: bool, bare: bool) -> str:
    """Write a pattern for a stem followed by an ending.

    :param stem: The stem; its first letter is matched as the caller says, the rest
        ignoring case and diacritics.
    :param head_exact: Whether the first letter keeps its case.
    :param bare: Whether the stem may also stand without an ending.
    :return: The pattern.
    """
    ending = _ENDING_PATTERN + ("?" if bare else "")
    if head_exact:
        return _letter(stem[0], exact_case=True) + f"(?i:{_letters(stem[1:])}{ending})"
    return f"(?i:{_letters(stem)}{ending})"


def _inflected(core: str, *, head_exact: bool) -> str:
    """Write a pattern for a word in every case it takes, as far as the rules reach.

    :param core: The word, without punctuation at either end.
    :param head_exact: Whether the first letter keeps its case.
    :return: The pattern.
    """
    if len(core) == 1:
        return _letter(core, exact_case=True) if head_exact else f"(?i:{_letters(core)})"
    if core[-1].lower() in _VOWELS and len(core) >= _MIN_DECLINED:
        variants = [_declined(core[:-1], head_exact=head_exact, bare=False)]
    else:
        variants = [_declined(core, head_exact=head_exact, bare=True)]
    if core[-2:].lower() in _DROPS_E:
        variants.append(_declined(core[:-2] + core[-1], head_exact=head_exact, bare=False))
    return "(?:" + "|".join(variants) + ")"


def _word(word: str, *, exact_first: bool) -> str:
    """Write a pattern for one word, punctuation at its ends kept as it is.

    :param word: The word.
    :param exact_first: Whether a capital first letter of a short word must be found as a
        capital (see :data:`_MIN_LOOSE_CASE`). A word written in lower case, and a long word,
        is always matched ignoring the case of its first letter.
    :return: The pattern.
    """
    lead, core, tail = _split_edges(word)
    exact = exact_first and core[:1].isupper() and len(core) < _MIN_LOOSE_CASE
    body = _inflected(core, head_exact=exact) if core else ""
    return re.escape(lead) + body + re.escape(tail)


def _phrase(words: Sequence[str], separator: str, *, exact_first: bool) -> str:
    """Write a pattern for words that follow one another, found only as whole words.

    :param words: The words, none empty.
    :param separator: The pattern that stands between two words.
    :param exact_first: Whether a capital first letter of a short word must be found as a
        capital; otherwise the whole phrase is matched ignoring case.
    :return: The pattern.
    """
    body = separator.join(_word(word, exact_first=exact_first) for word in words)
    start = _WORD_START if _bounded(words[0][0]) else ""
    end = r"(?!\w)" if _bounded(words[-1][-1]) else ""
    return start + body + end


def _is_acronym(position: str) -> bool:
    """Whether a position is short and has no lower-case letter, so it is matched as written."""
    short = len(re.findall(r"\w", position)) < _MIN_LOOSE_POSITION
    return short and not any(char.islower() for char in position)


def _edge(char: str, bound: str) -> str:
    """Write the bound at one end of a pattern: none after a letter of a script without word
    spaces (a Chinese position is found inside a sentence), the given one otherwise.
    """
    return "" if char.isalpha() and not _bounded(char) else bound


def _as_written(words: Sequence[str]) -> str:
    """Write a pattern for words found exactly as written, case and ending included.

    A word character may touch neither end, unless the end is a letter of a script without
    word spaces, so ``C#`` is not found in ``C#10`` and ``.NET`` is not found in ``ASP.NET``.
    """
    start, end = _edge(words[0][0], _WORD_START), _edge(words[-1][-1], r"(?!\w)")
    return start + r"\s+".join(map(re.escape, words)) + end


def _position_regex(position: str) -> str | None:
    """Write the pattern that finds a position, or None when it is not searched for.

    An acronym is found as written. A word, or a phrase with a word of two characters or
    more, is found in any case with Czech endings. A short one with lower-case letters and a
    symbol (c#, c++) is found as written, unless it holds a backslash, so ``\\n`` cannot tear
    an escape.
    """
    words = position.split()
    has_word_char = re.search(r"\w", position) is not None
    if _is_acronym(position):
        return _as_written(words) if has_word_char else None
    if any(_letters_and_digits(word) >= _MIN_NAME_PART for word in words):
        return _phrase(words, r"\s+", exact_first=False)
    return _as_written(words) if has_word_char and "\\" not in position else None


def _letters_and_digits(word: str) -> int:
    """Count the characters of a word that are not punctuation at its ends."""
    return len(_split_edges(word)[1])


def _row_head(head: str) -> str:
    """Write a pattern for an opinion row's head, found only where a row has it."""
    return f"(?<={re.escape(ROW_MARK)}){re.escape(head)}(?={re.escape(ROW_HEAD_END)})"


@dataclass(frozen=True)
class _Alt:
    """What one alternative of the pattern puts in place of what it finds.

    :ivar length: Of what it looks for; the longest alternative goes first.
    :ivar replacement: The label or placeholder.
    :ivar exact: Whether it is an acronym; of two of one length, it goes first.
    """

    length: int
    replacement: str
    exact: bool = False


@dataclass(frozen=True)
class _Matcher:
    """The patterns that find what a roster hides, and what to put in its place.

    :ivar pattern: One group per alternative, in the order of ``replacements``.
    :ivar replacements: The text that replaces what each alternative found; None keeps it.
    """

    pattern: re.Pattern[str]
    replacements: tuple[str | None, ...]


@dataclass
class _Participant:
    """One expert of the turn.

    :ivar number: The label's number.
    :ivar names: The expert's name, cleaned and as written, whole; each is searched for whole
        and word by word. For a stranger met only as a cut row it holds the words before the
        cut, and the last word when it has at least four letters, in place of the whole name.
    :ivar cuts: The name as a block shows it cut with dots, and without the dots, when it was
        cut; each is searched for as a whole phrase only, so a word cut off at the end of a
        long name (``The``) is not searched for alone.
    :ivar heads: Every row head an opinion of this expert has been rendered with.
    """

    number: int
    names: set[str] = field(default_factory=set)
    cuts: set[str] = field(default_factory=set)
    heads: set[str] = field(default_factory=set)


class TurnRoster:
    """The experts a turn has met, filled as opinions are fetched.

    A turn fetches opinions in a few places (ahead of the model, in a tool, for the roster
    alone), on the event loop and on executor threads, so every method takes the lock.
    The same name keeps its label whichever list it turns up in.

    :ivar incomplete: True while the turn is about a project whose opinions have not been read
        into the roster, so a name may be missing from it.
    :ivar other_script: True once the trace was found to hold another script; set and read on
        the tracing client's worker thread only.
    """

    def __init__(self) -> None:
        """Start with no participants."""
        self._lock = threading.Lock()
        self._by_name: dict[str, _Participant] = {}
        self._count = 0
        # True until the opinions of the project the turn is about are read into the roster.
        self.incomplete = False
        self.other_script = False
        # A position to the position as written and the participants holding it. An acronym is
        # keyed by its exact spelling, any other position case folded.
        self._positions: dict[str, tuple[str, set[int]]] = {}
        self._matcher: _Matcher | None = None

    @property
    def has_participants(self) -> bool:
        """Whether the turn has met anyone, past the registration limit too."""
        with self._lock:
            return self._count > 0

    def has_other_script_name(self) -> bool:
        """Whether a participant's name holds a letter that is not Latin.

        A single Greek letter counts here, because a name holds no formula.
        """
        with self._lock:
            return any(other_script_letters(name) for name in self._by_name)

    def add(self, opinions: Sequence[Expert]) -> None:
        """Register the experts of a list of opinions.

        Names and positions are kept whole and in composed Unicode form, both as a block
        shows them (cleaned) and as they were written, so a text that differs in either
        still matches.

        :param opinions: Opinions as fetched; an expert already registered keeps the label.
        """
        with self._lock:
            for opinion in opinions:
                participant = self._participant_of(opinion)
                if participant is not None:
                    self._remember(participant, opinion)
            self._matcher = None

    def _participant_of(self, opinion: Expert) -> _Participant | None:
        """Find or register the opinion's expert, or None; the caller holds the lock."""
        name = _comparable(clean_text(opinion.expert_name, _MATCH_LIMIT))
        if not name:
            return None
        cut = _comparable(clean_text(opinion.expert_name, EXPERT_LIMIT))
        # An expert first met as a stranger's row is keyed by the cut name, so look for that too.
        # Only the key: another fetched expert's cut is no proof of the same person.
        participant = self._by_name.get(name)
        if participant is None and cut != name and cut in self._by_name:
            # Once fetched the expert is keyed by the whole name, so that a second fetched
            # expert with the same cut does not take the row's label as well.
            participant = self._by_name[name] = self._by_name.pop(cut)
        if participant is None:
            if len(self._by_name) >= _MAX_REGISTERED:
                return None
            self._count += 1
            participant = self._by_name[name] = _Participant(self._count)
        participant.names.update((name, _comparable(" ".join(opinion.expert_name.split()))))
        if cut != name:  # a block shows a long name cut with dots; a model may quote it so
            participant.cuts.update((cut, cut.removesuffix("...")))
        return participant

    def _find(self, name: str) -> _Participant | None:
        """Find a participant by a name, whole or cut; the caller holds the lock."""
        found = self._by_name.get(name)
        if found is None:
            found = next((p for p in self._by_name.values() if name in p.cuts), None)
        return found

    def _remember(self, participant: _Participant, opinion: Expert) -> None:
        """Record the opinion's row head and position for its expert; the caller holds the lock."""
        participant.heads.add(_comparable(opinion_head(opinion)))
        full = clean_text(opinion.position, _MATCH_LIMIT)
        cut = clean_text(opinion.position, POSITION_LIMIT)  # as a block shows a long one
        forms = [full, " ".join(opinion.position.split())]
        if cut != full:
            forms += [cut, cut.removesuffix("...")]
        for position in forms:
            self._note_position(participant, position)

    def _note_position(self, participant: _Participant, position: str) -> None:
        """Record that a participant holds a position; the caller holds the lock.

        It is recorded as given and as the panel shows it, because a stored position may hold
        a character reference (``R&amp;D``) that a model quotes either way.
        """
        written, shown = _comparable(position), read_as_shown(position)
        # ``R&amp;D`` is found in any case as written, so ``R&D`` is too. An acronym of letters
        # alone, such as IT, stays as it is shown, or it would hit ordinary words.
        loose = shown != written and not "".join(shown.split()).isalpha()
        for form in (written, shown, *([shown.casefold()] if loose else [])):
            # A space written as a reference must not lengthen a one-letter position.
            spaced = " ".join(form.split())
            if len(spaced) >= _MIN_POSITION:
                key = spaced if _is_acronym(spaced) else spaced.casefold()
                _, holders = self._positions.setdefault(key, (spaced, set()))
                holders.add(participant.number)

    def _note_name_forms(self, owner: _Participant, name: str) -> None:
        """Record the forms of a new participant's name that the trace is searched for.

        The caller holds the lock.
        """
        if _looks_cut(name, EXPERT_LIMIT):
            dotless = name.removesuffix("...")
            owner.cuts.update((name, dotless))
            # Only the last word can be cut mid-word, so the words before it are whole,
            # and the last one, whole when the cut fell between words, is searched for
            # alone when it is long enough not to hit ordinary words.
            breaks = list(_NAME_SEPARATOR.finditer(dotless))
            if breaks:
                owner.names.add(dotless[: breaks[-1].start()])
                last = dotless[breaks[-1].end() :]
                if _letters_and_digits(last) >= _MIN_CUT_WORD:
                    owner.names.add(last)
        else:
            owner.names.add(name)

    def label_for(self, head: str) -> str:
        """Give the label of a row head, registering it as a new participant if it is unknown.

        The shape mask meets rows of experts the roster never fetched. Numbering them from 1
        would reuse the labels of the experts it did, so they get the next free ones. The head
        is split into a name and a position (see :func:`split_head`), and each is searched for
        in the rest of the trace under that label. A name the roster knows keeps its label,
        whatever position the row gives it.

        :param head: What stands between ``- `` and ``: `` in an opinion row. The name is read
            as the panel shows it, the position both so and as written.
        :return: The label, or the head itself when it is shown as one.
        """
        text, written = read_as_shown(head), _comparable(head)
        if EXPERT_LABEL.fullmatch(text):
            return head
        with self._lock:
            for participant in self._by_name.values():
                if {text, written} & participant.heads or text in participant.names:
                    return expert_label(participant.number)
            name, position = split_head(text)
            owner = self._find(name)
            if owner is None:
                self._count += 1
                if not name or len(self._by_name) >= _MAX_REGISTERED:
                    return expert_label(self._count)
                owner = self._by_name[name] = _Participant(self._count)
                self._note_name_forms(owner, name)
            owner.heads.add(text)
            for each in (position, split_head(written)[1]):
                self._note_position(owner, each)
                if _looks_cut(each, POSITION_LIMIT):
                    self._note_position(owner, each.removesuffix("..."))
            self._matcher = None
            return expert_label(owner.number)

    def drop_matcher(self) -> None:
        """Forget the built pattern, which is large; the next use of the roster builds it again."""
        with self._lock:
            self._matcher = None

    def matcher(self) -> "_Matcher | None":
        """Return the pattern for the participants registered so far.

        :return: The pattern, or None while nobody is registered.
        """
        with self._lock:
            if self._matcher is None and self._by_name:
                self._matcher = self._build()
            return self._matcher

    def _build(self) -> _Matcher:
        """Build the pattern; the caller holds the lock."""
        heads: dict[str, _Alt] = {}
        alts: dict[str, _Alt] = {}
        for participant in self._by_name.values():
            label = expert_label(participant.number)
            for head in participant.heads:
                heads.setdefault(_row_head(head), _Alt(len(head), label))
            for regex, alt in _name_alts(participant).items():
                alts.setdefault(regex, alt)
        for regex, alt in self._position_alts().items():
            alts.setdefault(regex, alt)
        return _assemble(heads, alts)

    def _position_alts(self) -> dict[str, _Alt]:
        """Write the alternatives for the positions; the caller holds the lock."""
        found: dict[str, _Alt] = {}
        for position, numbers in self._positions.values():
            regex = _position_regex(position)
            if regex is None:
                continue
            only = next(iter(numbers)) if len(numbers) == 1 else None
            replacement = "[position]" if only is None else f"[position of {expert_label(only)}]"
            found.setdefault(regex, _Alt(len(position), replacement, _is_acronym(position)))
        return found


def _name_alts(participant: _Participant) -> dict[str, _Alt]:
    """Write the alternatives that find a participant's name: the whole and each part."""
    label = expert_label(participant.number)
    found: dict[str, _Alt] = {}
    for name in participant.names:
        parts = [p for p in _NAME_SEPARATOR.split(name) if p]
        # The whole name is searched for even when its parts are too short to be searched for
        # alone (J K), so such a name is not left as it is.
        if len(parts) > 1 and sum(map(_letters_and_digits, parts)) >= _MIN_NAME_PART:
            phrase = _phrase(parts, _NAME_SEPARATOR.pattern, exact_first=False)
            found.setdefault(phrase, _Alt(len(name), label))
        for part in parts:
            if _letters_and_digits(part) >= _MIN_NAME_PART:
                found.setdefault(_phrase([part], "", exact_first=True), _Alt(len(part), label))
    for cut in participant.cuts:
        parts = [p for p in _NAME_SEPARATOR.split(cut) if p]
        if sum(map(_letters_and_digits, parts)) >= _MIN_NAME_PART:
            phrase = _phrase(parts, _NAME_SEPARATOR.pattern, exact_first=False)
            found.setdefault(phrase, _Alt(len(cut), label))
    return found


def _assemble(heads: dict[str, _Alt], alts: dict[str, _Alt]) -> _Matcher:
    """Join the row heads, then the names and positions, into one pattern, longest first.

    An acronym goes first of two of one length, so a tie does not depend on who was met first.
    """
    row_heads = sorted(heads.items(), key=lambda item: -item[1].length)
    ordered = sorted(alts.items(), key=lambda item: (-item[1].length, not item[1].exact))
    # Nearly every alternative begins by checking for the start of a word. Checked once for
    # all of them, the engine skips the middle of a word without trying each.
    at_word_start = [
        (r.removeprefix(_WORD_START), a) for r, a in ordered if r.startswith(_WORD_START)
    ]
    elsewhere = [(r, a) for r, a in ordered if not r.startswith(_WORD_START)]
    # The row heads stay in the pattern for a row outside a block, which the shape mask does
    # not read.
    pieces = [f"({_PLACEHOLDER})", *(f"({regex})" for regex, _ in row_heads)]
    if at_word_start:
        pieces.append(_WORD_START + "(?:" + "|".join(f"({r})" for r, _ in at_word_start) + ")")
    pieces.extend(f"({regex})" for regex, _ in elsewhere)
    replacements = (None, *(a.replacement for _, a in [*row_heads, *at_word_start, *elsewhere]))
    return _Matcher(re.compile("|".join(pieces)), replacements)


def _replacement(matcher: _Matcher, match: re.Match[str]) -> str | None:
    """Give what takes the place of a match, or None for a label that is passed over."""
    return matcher.replacements[(match.lastindex or 1) - 1]


def mask_participants(text: str, roster: TurnRoster) -> str:
    """Replace the participants' names and positions in a text with their labels.

    The text is read once and what is put in is never read again, and a label or a position
    placeholder that is already in the text is passed over, so a label cannot be mistaken for
    a name. An opinion row whose head the roster knows becomes ``- Expert N: <values>``.

    :param text: Any text. It is read in the form names are compared in (see
        :func:`_comparable`), so a name typed with a combining accent, in full-width letters
        or with an invisible character in it is found.
    :param roster: The turn's participants.
    :return: The text with every name replaced by ``Expert N`` and every position by
        ``[position of Expert N]``, or by ``[position]`` when several hold it, in the form it
        was read in. When nothing is replaced, the text as it was given.
    """
    matcher = roster.matcher()
    if matcher is None or not text:
        return text
    read = _comparable(text)

    def replace(match: re.Match[str]) -> str:
        replacement = _replacement(matcher, match)
        return match.group(0) if replacement is None else replacement

    masked = matcher.pattern.sub(replace, read)
    return text if masked == read else masked


def _accented(marked: str) -> str:
    """Put each accent that follows a mark on the letter before the marks too.

    So ``Mu&#776;ller`` is read with its umlaut. Where no single character is both, the letter
    stays. The length is kept.
    """

    def compose(match: re.Match[str]) -> str:
        both = unicodedata.normalize("NFC", match[1] + match[3])
        return (both if len(both) == 1 else match[1]) + match[2] + match[3]

    accents = re.escape("".join(c for c in set(marked) if unicodedata.category(c) == "Mn"))
    pattern = f"(\\w)({_MARK.pattern}+)([{accents}])"
    return re.sub(pattern, compose, marked) if accents else marked


def _reading(marked: str, kept: str) -> tuple[str, list[int]]:
    """Write one reading of a marked text, with some marks left in it.

    The other marks are taken out, and an accent that follows a mark too, unless the reading
    is in ``_WITH_ACCENTS``.

    :param marked: A text from :func:`_marked`.
    :param kept: The marks that stay.
    :return: The reading, and for each character taken out the index in it before which it stood.
    """
    taken = [f"[{mark}]" for mark in _MARKS if mark not in kept]
    accents = "".join(c for c in set(marked) if unicodedata.category(c).startswith("M"))
    if accents and kept not in _WITH_ACCENTS:
        taken.append(f"(?<={_MARK.pattern})[{re.escape(accents)}]")
    out = re.compile("|".join(taken) or "(?!)")
    gaps = [found.start() - order for order, found in enumerate(out.finditer(marked))]
    return out.sub("", marked), gaps


def _spans(marked: str, matcher: _Matcher) -> list[tuple[int, int, str]]:
    """Find what to hide in any reading of a marked text.

    :param marked: A text from :func:`_marked`.
    :param matcher: The pattern of the roster.
    :return: ``(start, end, replacement)`` in the text without marks; they may overlap.
    """
    marks = [mark.start() for mark in _MARK.finditer(marked)]
    found: list[tuple[int, int, str]] = []
    # A dict, so that a reading that several sets of marks give is searched once.
    texts = dict.fromkeys((marked, _accented(marked)))
    for reading, gaps in dict(_reading(t, kept) for t in texts for kept in _READINGS).items():
        for match in matcher.pattern.finditer(reading):
            replacement = _replacement(matcher, match)
            if replacement is None:
                continue
            first, last = (at + bisect_right(gaps, at) for at in (match.start(), match.end() - 1))
            start, end = first - bisect_left(marks, first), last - bisect_left(marks, last) + 1
            found.append((start, end, replacement))
    return found


def _merged(found: Iterable[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Join the spans that overlap, each with the replacement of the longest one in it.

    Of two that cover the same text, the one given first counts.
    """
    spans: list[tuple[int, int, str]] = []
    longest = 0
    for start, end, replacement in sorted(found, key=lambda span: span[:2]):
        if spans and start < spans[-1][1]:
            first, last, chosen = spans[-1]
            if end - start > longest:
                longest, chosen = end - start, replacement
            spans[-1] = (first, max(last, end), chosen)
        else:
            longest = end - start
            spans.append((start, end, replacement))
    return spans


# What stands for a backslash in a head the recorder gives back, so that no later pass finds a
# line break inside it. A shown text holds no mark, so the backslash can be put back.
_HELD_BACKSLASH = _SIGN


class _HeadRecorder(TurnRoster):
    """A stand-in for a roster while rows are read, which notes the label of each row head.

    It gives every head back at its own length with the backslashes held, so that the rows
    stay where they are and a later pass does not split a head, as no label would be split.
    """

    def __init__(self, roster: TurnRoster) -> None:
        """Note the labels that ``roster`` gives."""
        super().__init__()
        self._roster = roster
        self.labels: dict[str, str] = {}

    def label_for(self, head: str) -> str:
        """Ask the roster for the head's label, once; the head comes back with no break in it."""
        held = head.replace("\\", _HELD_BACKSLASH)
        if held not in self.labels:
            self.labels[held] = self._roster.label_for(held.replace(_HELD_BACKSLASH, "\\"))
        return held


def _head_spans(shown: str, labels: dict[str, str]) -> Iterator[tuple[int, int, str]]:
    """Find every place where a noted head stands as a row has it.

    Each row mark is looked up by the lengths of the heads. One pattern of all the heads would
    slow down with their number, which the roster's cap does not bound.

    :param shown: A text as the panel shows it, its backslashes held as the heads' are.
    :param labels: The label of each row head.
    :return: ``(start, end, label)``.
    """
    lengths = {len(head) for head in labels if head}
    for mark in re.finditer(re.escape(ROW_MARK), shown):
        start = mark.end()
        for end in (start + length for length in lengths):
            # A head that is a label already is its own label, and stays.
            if (
                shown.startswith(ROW_HEAD_END, end)
                and labels.get(head := shown[start:end], head) != head
            ):
                yield start, end, labels[head]


def mask_as_shown(text: str, roster: TurnRoster, rows: Callable[[str, TurnRoster], object]) -> str:
    """Hide the participants in a string as it is written and as the chat panel shows it.

    No single reading finds everything: a decoded letter completes a name, and a decoded or
    folded sign can glue one to the letters beside it. So several readings are searched (see
    ``_READINGS``), and everything any of them finds is hidden.

    :param text: Any string, its opinions rows already masked as written.
    :param roster: The turn's participants.
    :param rows: Asks a roster for the label of every row head in the opinions blocks of a
        text. It is given the shown form, in which a block may stand that the written one does
        not, and only what it asks is used.
    :return: The shown form with labels, or, when it holds nothing to hide, what
        :func:`mask_participants` makes of the text as written.
    """
    marked = _marked(text)
    shown = _MARK.sub("", marked)
    recorder = _HeadRecorder(roster)
    rows(shown, recorder)
    if not recorder.labels and marked == shown == _comparable(text):
        return mask_participants(text, roster)
    # Fetched after the rows, which may have added a participant.
    matcher = roster.matcher()
    # The heads go first, so that a row keeps its own label where its head is also a name.
    found = list(_head_spans(shown.replace("\\", _HELD_BACKSLASH), recorder.labels))
    if matcher:
        found += _spans(marked, matcher)
    spans = _merged(found)
    if not spans:
        return mask_participants(text, roster)
    pieces: list[str] = []
    done = 0
    for start, end, replacement in spans:
        # A digit right after a label would read as another participant's.
        gap = " " if replacement[-1].isdecimal() and shown[end : end + 1].isdecimal() else ""
        pieces += (shown[done:start], replacement, gap)
        done = end
    pieces.append(shown[done:])
    return "".join(pieces)
