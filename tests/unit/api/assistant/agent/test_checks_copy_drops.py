"""Tests for a verbatim copy of a name that cuts a URL scheme, a citation or a date."""

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import find_ungrounded_numbers, repeated_names
from tests.unit.api.assistant.agent.test_service import _ctx

_HTTP = "Visit http://x.y/page?id=5 now"
_HTTPS = "Visit https://x.y/page?id=5 now"
_QUERY = "See https://x.y/a?7 now"
_DECORATION = {"greater": ">", "hash": "#", "star": "*", "underscore": "_", "dash": "-"}


def _case(name, answer, copy, expected):
    """Build a row: the answer is checked with one copy and gives the expected numbers."""
    return pytest.param(answer, copy, expected, id=name)


# What the plain scan reads, and so what a copy that overlaps what it drops must give when it
# holds no number outside the drop: nothing is left to mask, and no number lands in a list of
# names.
# fmt: off
_AS_PLAIN = [
    # A copy that holds only a part of a URL scheme ends or starts where the URL is cut.
    _case("http-cut-before-the-colon", _HTTP, "Visit http", []),
    _case("http-cut-after-the-colon", _HTTP, "Visit http:", []),
    _case("http-cut-after-one-slash", _HTTP, "Visit http:/", []),
    _case("https-cut-before-the-colon", _HTTPS, "Visit https", []),
    _case("https-cut-after-the-colon", _HTTPS, "Visit https:", []),
    _case("https-cut-after-one-slash", _HTTPS, "Visit https:/", []),
    _case("two-slashes-start-the-copy", _QUERY, "//x.y/a", []),
    _case("one-slash-starts-the-copy", _QUERY, "/x.y/a", []),
    _case("two-slashes-start-the-copy-of-an-http-url", "See http://x.y/a?7 now", "//x.y/a", []),
    _case("one-slash-starts-the-copy-of-an-http-url", "See http://x.y/a?7 now", "/x.y/a", []),
    _case("cut-scheme-and-a-number-after-the-url", _HTTP.replace("now", "and 42"), "Visit http:", ["42"]),
    _case("cut-slashes-and-a-number-after-the-url", _QUERY.replace("now", "and 42"), "//x.y/a", ["42"]),
    # A copy that cuts a dotted date: its last part is the copy's start or its first part its end.
    _case("copy-starts-at-the-year", "1. 2. 2027 Plan x", "2027 Plan", []),
    _case("copy-ends-at-the-day", "Plan 1. 2. 2027", "Plan 1", []),
    _case("copy-ends-at-a-two-digit-day", "Plan 12. 2. 2027", "Plan 12", []),
    _case("copy-starts-at-the-year-and-a-number-after-it", "1. 2. 2027 Plan and 42", "2027 Plan", ["42"]),
    _case("number-stated-again-outside-the-date", "1. 2. 2027 Plan says 2027", "2027 Plan", ["2027"]),
    _case("day-stated-again-outside-the-date", "Plan 1. 2. 2027 says 1", "Plan 1", ["1"]),
    _case("number-after-the-year-in-the-copy", "1. 2. 2027 Plan 5", "2027 Plan", ["5"]),
    _case("iso-date-alone-in-the-copy", "x 2027-05-17 Plan y", "2027-05-17 Plan", []),
    # A URL runs to the first whitespace, and the plain scan drops it before it looks for dates,
    # so the copy that starts inside one is read as the plain scan reads the rest: the offset of
    # the part after the URL is the part's own, and no date or citation the URL cut is made up.
    _case("copy-starts-in-a-url-and-a-date-follows", "see https://x.y Plan 1. 2. 2027 and 42", "https://x.y Plan 1", ["42"]),
    # The plain scan drops a link's target first: `9)1. 2. 2027` is no date there, and the copy
    # reaches from the target into the text after it, so it must read what the plain scan reads.
    _case("copy-reaches-out-of-a-link-target", "[x](https://x.y/z?9)1. 2. 2027", "/x.y/z?9)1. 2", []),
    # A full-width bracket pairs with another as it stands, so a copy keeps it. A square bracket
    # inside full-width ones is a citation, as the panel draws it, so its number is not reported.
    _case("copy-ends-in-a-fullwidth-bracket", "\u3010[1] Plan\u3010 x\u3011", "Plan\u3010", []),
    _case("copy-ends-in-a-closing-fullwidth-bracket", "\u3010doc[1] Plan\u3011 x", "Plan\u3011", []),
    _case("copy-starts-in-a-citation-and-ends-in-a-fullwidth-bracket",
          "\u3010[Source 1, 3]ref\u3010 ; 4242 ; \u3011](. http:2027", "3]ref\u3010", ["4242", "2027"]),
    # The decoration characters that can stand before a number (a hyphen is its minus sign) are
    # kept by a copy as written; this line is no list item (``-1`` is no bullet), so its number
    # is read, with or without the copy.
    _case("copy-starts-in-the-decoration-before-a-number", " -1.*_\thttp://", "_\thttp://", ["-1"]),
    # A copy that cuts a citation, from either side or with a link target after it.
    _case("copy-ends-at-the-first-number", "[Source 1, 3]", "Source 1", []),
    _case("copy-ends-at-the-first-number-of-a-label", "[doc 2, 5]", "doc 2", []),
    _case("copy-ends-at-the-first-number-and-a-later-one", "[Source 1, 3] and 42", "Source 1", ["42"]),
    _case("first-number-stated-again-outside", "[Source 1, 3] says 1", "Source 1", ["1"]),
    _case("copy-holds-the-opening-bracket", "Report [2, 3]", "Report [2", []),
    _case("number-stated-again-after-the-bracket", "Report [2, 3] says 3", "Report [2", ["3"]),
    _case("citation-in-fullwidth-brackets", "\u3010Source 1, 3\u3011", "Source 1", []),
    _case("citation-in-fullwidth-brackets-and-a-number", "\u3010Source 1, 3\u3011 and 42", "Source 1", ["42"]),
    _case("citation-in-a-link", "[[Source 1, 3]](https://x.y/z?9) now", "Source 1", []),
    _case("citation-in-a-link-and-a-number", "[[Source 1, 3]](https://x.y/z?9) and 42", "Source 1", ["42"]),
]
# fmt: on


def _sorted_out(answer, *, project=(), expert=()):
    """Run the number check of a turn that was shown the given project and expert names."""
    ctx = _ctx()
    ctx.project_name_copies = list(project)
    ctx.expert_name_copies = list(expert)
    checked = service_module._check_numbers(answer, [], ctx)
    return checked.ungrounded, checked.project_name, checked.expert_name


class TestCopiesThatCutADrop:
    """A copy that cuts a URL, a citation or a date adds no number to what the plain scan reads."""

    @pytest.mark.parametrize(("answer", "name", "expected"), _AS_PLAIN)
    def test_the_copy_reads_as_the_plain_scan_reads_it(self, answer, name, expected):
        """
        GIVEN an answer and a name that shares a character with a URL scheme the name cuts, a
              citation or a date of the answer (the table above: each part of the URL scheme, a
              dotted or an ISO date, a citation cut from either side), and a number that the
              plain scan reports, if any
        WHEN it is checked with the name as a copy
        THEN it gives the numbers the plain scan gives and none that the cut dropped
        """
        assert find_ungrounded_numbers(answer, []) == expected
        assert find_ungrounded_numbers(answer, [], copies=[name]) == expected

    @pytest.mark.parametrize(("answer", "name", "expected"), _AS_PLAIN)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_check_warns_of_the_stated_numbers_only(self, answer, name, expected, kind):
        """
        GIVEN the same answer and name, shown to the model as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN the numbers the plain scan reports are ungrounded, and neither name list holds one
        """
        assert _sorted_out(answer, **{kind: [name]}) == (expected, [], [])


# A copy masks its digits outside every citation and date, so its numbers go to a list of names,
# whether it overlaps one or not.
# fmt: off
_BESIDE = [
    _case("citation-after-the-copy", "Plan 7 [1]", "Plan 7", ([], ["7"])),
    _case("citation-glued-to-the-copy", "Plan 7[1]", "Plan 7", ([], ["7"])),
    _case("citation-before-the-copy", "[1] Plan 7", "Plan 7", ([], ["7"])),
    _case("citation-of-words-after-the-copy", "Plan 7 [Source 1]", "Plan 7", ([], ["7"])),
    # The brackets of a link are no citation: the panel shows its text without them.
    _case("copy-in-the-text-of-a-link", "[Source 1, 3](https://x.y/z?9) now", "Source 1", (["3"], ["1"])),
    _case("date-after-the-copy", "Plan 5 on 1. 2. 2027", "Plan 5", ([], ["5"])),
    _case("date-after-the-copy-and-a-number", "Plan 7 on 1. 2. 2027 and 42", "Plan 7", (["42"], ["7"])),
    _case("citation-and-date-after-the-copy", "Plan 7 [1, 2] 1. 2. 2027", "Plan 7", ([], ["7"])),
    _case("copy-before-the-citation-it-would-cut", "Source 1 is 5 [Source 1, 3]", "Source 1", (["5"], ["1"])),
    _case("copy-after-the-citation-it-would-cut", "[Source 1, 3] Source 1", "Source 1", ([], ["1"])),
    _case("copy-after-the-citation-and-a-number", "[Source 1, 3] and Source 1 again 9", "Source 1", (["9"], ["1"])),
    _case("second-copy-clear-of-the-date", "1. 2. 2027 Plan 5 and 2027 Plan 5", "2027 Plan 5", ([], ["5", "2027"])),
    _case("copy-and-date-in-one-answer", "2027 Plan 5 and 1. 2. 2027", "2027 Plan 5", ([], ["2027", "5"])),
    # What a copy holds outside the drop it overlaps is masked, and the drop stays as written: a
    # filler inside a date would leave its day and month to be read, so none of 1 and 2 is listed.
    _case("number-after-the-date-in-the-copy", "1. 2. 2027 Plan 5", "2027 Plan 5", ([], ["5"])),
    _case("iso-date-and-a-number-in-the-copy", "x 2027-05-17 Plan 5 y", "2027-05-17 Plan 5", ([], ["5"])),
    _case("copy-holds-the-closing-bracket", "[2, 3] Report 5", "3] Report 5", ([], ["5"])),
    _case("copy-starts-with-a-closing-fullwidth-bracket", "\u3010doc[1]\u3011 Plan 5", "\u3011 Plan 5", ([], ["5"])),
    _case("date-outside-a-url-that-holds-another", "see https://x.y/2027-05-17 and 1. 2. 2027 Plan 5", "2027 Plan 5", ([], ["5"])),
    _case("date-outside-a-url-before-it", "see 1. 2. 2027 Plan 5 at https://x.y/z", "2027 Plan 5", ([], ["5"])),
    _case("drop-in-the-middle-of-the-copy", "Plan 1. 2. 2027 x 5", "Plan 1. 2. 2027 x 5", ([], ["5"])),
    _case("drop-in-the-middle-and-a-number-after", "Plan 1. 2. 2027 x 5 and 99", "Plan 1. 2. 2027 x 5", (["99"], ["5"])),
    _case("drop-at-the-end-of-the-copy", "Plan 5 on 1. 2. 2027", "Plan 5 on 1. 2. 2027", ([], ["5"])),
    _case("citation-in-the-middle-of-the-copy", "Plan 4 [Source 1, 3] x 9", "Plan 4 [Source 1, 3] x 9", ([], ["4", "9"])),
    _case("lowercase-copy-with-a-date-later", "see pilot 1. 2. 2027 x 7", "pilot 1. 2. 2027 x 7", ([], ["7"])),
    _case("number-before-a-lowercase-copy-is-checked", "see 2. pilot 1. 2. 2027 x 7", "pilot 1. 2. 2027 x 7", (["2"], ["7"])),
    _case("lowercase-copy-twice-with-a-number-before-the-second", "pilot 1. 2. 2027 x 7 and 2. pilot 1. 2. 2027 x 7", "pilot 1. 2. 2027 x 7", (["2"], ["7"])),
    # A scheme the copy cuts is kept, and the digits of the copy before it are still masked.
    _case("number-in-front-of-a-cut-scheme", "Plan 7 http://x.y/z?3 then 9", "Plan 7 http:", (["9"], ["7"])),
    _case("number-in-front-of-a-scheme-without-a-url", "Plan 7 http then 9", "Plan 7 http", (["9"], ["7"])),
    _case("slash-without-a-url", "run /usr/bin 7 now", "/usr/bin 7", ([], ["7"])),
    # The plain scan drops a URL and a link target before it looks for a date or a citation, so
    # one inside them is no drop, and a copy that reaches out of the URL is masked.
    _case("url-cuts-the-citation", "see https://x.y/[1, 3] Plan 5", "3] Plan 5", ([], ["3", "5"])),
    # The URL eats the day, so the plain scan reads 2 and 2027.5; the copy masks them, but the name
    # read alone does not hold them, so they stay ungrounded, and no 2027 of a made-up date appears.
    _case("url-eats-the-day-of-a-dotted-date", "http://x.y/page?id=5Dr.;1. 2. 2027.5, http://x.y/page?id=5", ";1. 2. 2027.5, http", (["2", "2027.5"], [])),
    # The plain scan drops an ISO date before a dotted one, so a dotted date that an ISO date
    # overlaps is no date: its month is read, and a copy holds it.
    _case("iso-date-eats-the-dotted-one", "1. 3. 2027-05-17 Plan 5", "1. 3. 2027-05-17 Plan 5", ([], ["3", "5"])),
    _case("iso-date-eats-the-dotted-one-and-the-copy-starts-in-it", "1. 3. 2027-05-17 Plan 5", "2027-05-17 Plan 5", (["3"], ["5"])),
    # A copy that ends in the decoration of a list marker keeps it, or the marker is gone and the
    # number after it is read. After ``_`` there is no list: the ``1`` is text, as the panel shows
    # it, and it is read. After ``#`` it is a heading's number, which counts as numbering.
    *[_case(f"copy-ends-in-the-decoration-{name}", f"Plan A 2\ndoc x\n{mark}  1. x\n",
            f"Plan A 2\ndoc x\n{mark}", ([], ["2"]) if mark in ">*-#" else (["1"], ["2"]))
      for name, mark in _DECORATION.items()],
    # Markers at the start of the line are broken off after the copy is found, at the places the
    # masking moved them to; a copy that starts after them keeps its place.
    _case("copy-after-a-bullet-and-a-marker-at-the-line-start", "- 3. 2027 Plan 5",
          "2027 Plan 5", (["3"], ["2027", "5"])),
    _case("copy-holds-a-list-marker-and-a-link", " -1.*_\thttp://", " -1.*_\thttp://",
          ([], ["-1"])),
    _case("iso-date-in-a-url-ends-in-the-copy", "see https://x.y/2027-05-17 Plan 5", "x.y/2027-05-17 Plan 5", ([], ["5"])),
    _case("dotted-date-in-a-url", "see https://x.y/1.2.2027 Plan 5", "x.y/1.2.2027 Plan 5", ([], ["5"])),
    _case("citation-in-a-url", "see https://x.y/[1,3] Plan 5", "x.y/[1,3] Plan 5", ([], ["5"])),
    _case("iso-date-in-a-url-and-a-date-after-it", "see https://x.y/2027-05-17 Plan 5 on 1. 2. 2027", "x.y/2027-05-17 Plan 5", ([], ["5"])),
    _case("iso-date-in-a-link-target", "[x](https://x.y/2027-05-17) Plan 5", "x.y/2027-05-17) Plan 5", ([], ["5"])),
    _case("iso-date-in-a-link-target-without-a-scheme", "[x](Plan/2027-05-17) Plan 5", "Plan/2027-05-17) Plan 5", ([], ["5"])),
]
# fmt: on


class TestCopiesBesideADrop:
    """A copy is masked outside the citations and dates it overlaps, and whole when it overlaps none."""

    @pytest.mark.parametrize(("answer", "name", "expected"), _BESIDE)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_of_the_copy_goes_to_the_list_of_its_kind(
        self, answer, name, expected, kind
    ):
        """
        GIVEN an answer that repeats a name that holds a number, next to a citation, a date or
              a URL scheme that the name does not overlap, or one that overlaps a date or a
              citation of the answer with a number outside it, or sits in a URL or a link
              target that holds one, as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN the number the name holds outside the drop is listed as the name's, in the list of
             its kind, no number of the drop is read, and the numbers stated outside any name
             stay ungrounded
        """
        ungrounded, named = expected
        listed = (named, []) if kind == "project" else ([], named)

        assert _sorted_out(answer, **{kind: [name]}) == (ungrounded, *listed)


# What the masked scan itself reads (``find_ungrounded_numbers`` with copies), where the number
# check of a turn would hide it: the order in which the plain scan drops things shows here.
# fmt: off
_MASKED = [
    pytest.param(
        "1. 3. 2027-05-17 Plan 5", ["2027-05-17 Plan 5"], [], ["3"],
        id="iso-date-goes-before-the-dotted-one-it-overlaps",
    ),
    pytest.param(
        "1. 3. 2027-05-17 Plan 5", ["1. 3. 2027-05-17 Plan 5"], [], [],
        id="a-copy-holds-the-month-the-iso-date-frees",
    ),
    pytest.param(
        "1. 2. 2027 Plan 5 x", ["Plan 5"], ["2027 Plan 5"], ["5"],
        id="a-longer-kept-copy-covers-the-copy-inside-it",
    ),
    pytest.param(
        "[Source 1, 3] Plan 5", ["Plan 5"], ["Source 1, 3] Plan 5"], ["5"],
        id="a-kept-copy-in-a-citation-covers-the-copy-after-it",
    ),
    pytest.param(
        "see https://x.y/2027-05-17 Plan 5", ["Plan 5"], ["x.y/2027-05-17 Plan 5"], ["5"],
        id="a-kept-copy-reaching-out-of-a-url-covers-the-copy-in-it",
    ),
    pytest.param(
        "Plan 1. 2. 2027 x 5", ["Plan 1. 2. 2027 x 5"], ["2027 x 5"], [],
        id="a-longer-copy-covers-the-kept-one-inside-it",
    ),
    pytest.param(
        "[Source 1, 3] Plan 5", ["Source 1, 3] Plan 5"], ["Plan 5"], [],
        id="a-copy-in-a-citation-covers-the-kept-one-after-it",
    ),
    pytest.param(
        "\u3010doc[1]\u3011 Plan 5", ["\u3011 Plan 5"], [], [],
        id="copy-starts-with-a-closing-fullwidth-bracket",
    ),
]
# fmt: on


class TestMaskedReading:
    """What the scan reads of an answer with copies, and with kept ones, beside the drops."""

    @pytest.mark.parametrize(("answer", "copies", "kept", "expected"), _MASKED)
    def test_the_scan_reads_the_numbers_outside_the_masked_copies(
        self, answer, copies, kept, expected
    ):
        """
        GIVEN an answer with citations, dates or URLs and copies of names that overlap them,
              some of them kept as written
        WHEN it is checked with the copies and the kept ones
        THEN the numbers read are those outside every masked copy: the longest copy covers an
             occurrence, a kept one stays as written, and a drop is made in the plain order
        """
        assert find_ungrounded_numbers(answer, [], copies=copies, kept=kept) == expected

    @pytest.mark.parametrize(("answer", "name", "expected"), _BESIDE)
    def test_a_name_in_both_lists_is_the_projects(self, answer, name, expected):
        """
        GIVEN a name shown to the model as a project's and as an expert's, whose copy overlaps
              a citation, a date or a URL
        WHEN the answer is checked
        THEN the numbers of the name are the project's, and the expert's list holds none
        """
        ungrounded, named = expected

        assert _sorted_out(answer, project=[name], expert=[name]) == (ungrounded, named, [])


class TestRepeatedNames:
    """A name is repeated when a copy of it is found, wherever it lies, as it is when masking."""

    @pytest.mark.parametrize(
        ("answer", "name", "expected"),
        [
            pytest.param("[Source 1, 3]", "Source 1", True, id="inside-a-citation"),
            pytest.param("Plan 1. 2. 2027", "Plan 1", True, id="ending-in-a-date"),
            pytest.param("1. 2. 2027 Plan 5", "2027 Plan 5", True, id="starting-in-a-date"),
            pytest.param("Plan 7 [1]", "Plan 7", True, id="beside-a-citation"),
            pytest.param(_HTTP, "Visit http:", True, id="cutting-a-scheme"),
            pytest.param(
                "see https://x.y/2027-05-17 Plan 5",
                "x.y/2027-05-17 Plan 5",
                True,
                id="reaching-out-of-a-url-with-a-date",
            ),
            pytest.param("1. 2. 2027 Plan 5", "2028 Plan 5", False, id="a-name-the-answer-lacks"),
        ],
    )
    def test_a_copy_counts_wherever_it_is(self, answer, name, expected):
        """
        GIVEN an answer and a name, with a copy that overlaps a citation or a date, one beside
              it, one that cuts a URL scheme, or none
        WHEN the names the answer repeats are listed
        THEN the name is listed when a copy of it is found, for the part of the copy outside a
             citation or a date is masked and its numbers belong to the name
        """
        assert repeated_names(answer, [name]) == ([name] if expected else [])
