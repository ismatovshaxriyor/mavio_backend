"""Comparing generated text with what it claims to rest on: words and figures.

A figure can be written in several ways ("45 000", "45,000", "45.000") and some strings can be
read in several ways ("1.500", "5 100"). A claimed figure is supported if a sensible reading of
the known texts gives it, and never otherwise.
"""

import re
import unicodedata

# What models change when they copy a passage. NFKC leaves all of these as they are; it does turn
# the non-breaking, thin and narrow spaces into plain ones.
_TYPOGRAPHY = str.maketrans(
    {
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u02bc\u2032", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033", '"'),
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
        # Invisible: soft hyphen, zero-width space and joiners, word joiner, byte order mark.
        **dict.fromkeys("\u00ad\u200b\u200c\u200d\u2060\ufeff", None),
    }
)
# Digit groups joined by one character each. A line break or ", " ends a chunk.
_CHUNK = r"\d+(?:[ '.,]\d+)*"
_ANY_CHUNK = re.compile(_CHUNK)
# Not preceded by a letter or digit: "B2B" and "v2.4" are names, not figures.
_FIGURE_CHUNK = re.compile(rf"(?<![A-Za-z0-9.]){_CHUNK}")
# "Week 2" counts a plan, it claims nothing.
_ORDINAL = re.compile(r"\b(?:week|day|month|phase|step)s?\s+\d{1,2}(?!\d|[ '.,]\d)", re.IGNORECASE)
# No single number has more digit groups; it also bounds the work on long columns of figures.
_MAX_GROUPS = 8


def _normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_TYPOGRAPHY)


def flat(text: str) -> str:
    """For comparing only: what is stored stays as it was."""
    return " ".join(_normal(text).split()).casefold()


def _decimal(whole: str, fraction: str) -> str:
    fraction = fraction.rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def _thousands(groups, separators) -> bool:
    """1-3 digits, then groups of exactly three behind one and the same separator."""
    return (
        1 <= len(groups[0]) <= 3
        and groups[0][0] != "0"
        and len(set(separators)) <= 1
        and all(len(group) == 3 for group in groups[1:])
    )


def _readings(groups, separators) -> set[str]:
    """The values the whole of `groups` can stand for as one number; none if it cannot be one."""
    if len(groups) == 1:
        return {groups[0]}
    values = set()
    if _thousands(groups, separators):
        values.add("".join(groups))
    last = separators[-1]
    if len(groups) == 2:
        # "1.500" is also one and a half; "1.000" is only a thousand.
        grouped_zeros = groups[1] == "000" and _thousands(groups, separators)
        if last in ".," and not grouped_zeros:
            values.add(_decimal(*groups))
    elif last in ".," and last != separators[-2] and _thousands(groups[:-1], separators[:-1]):
        values.add(_decimal("".join(groups[:-1]), groups[-1]))
    elif not values and set(separators) == {"."}:
        values.add(".".join(groups))  # a date or a version
    return values


class _Chunk:
    def __init__(self, text: str):
        parts = re.split(r"([ '.,])", text)
        self.groups, self.separators = parts[::2], parts[1::2]
        kinds = set(self.separators)
        # "10,20,30" lists numbers, "04.01.2027" holds a year.
        self.listed = len(self.separators) > 1 and (
            (kinds == {","} and not _thousands(self.groups, self.separators))
            or (kinds == {"."} and any(len(group) == 4 for group in self.groups))
        )

    def may_split(self, at: int) -> bool:
        """Whether another number can begin with group `at`."""
        if at in (0, len(self.groups)):
            return True
        if self.separators[at - 1] in ".,":
            return self.listed
        # "45 000" is one number: nobody starts the next one with "000".
        group = self.groups[at]
        return not (len(group) == 3 and group[0] == "0" and len(self.groups[at - 1]) <= 3)

    def span(self, start: int, end: int) -> set[str]:
        if end - start > _MAX_GROUPS:
            return set()
        return _readings(self.groups[start:end], self.separators[start : end - 1])

    def every_value(self) -> set[str]:
        """Each number that some reading of the chunk holds."""
        values = set()
        for start in range(len(self.groups)):
            if self.may_split(start):
                for end in range(start + 1, min(len(self.groups), start + _MAX_GROUPS) + 1):
                    if self.may_split(end):
                        values |= self.span(start, end)
        return values

    def supported(self, known: set[str]) -> bool:
        """A chunk that can be one number is taken as that number. Otherwise it is several, and
        each of them has to be known."""
        whole = self.span(0, len(self.groups))
        if whole:
            return bool(whole & known)
        reached = {0}
        for end in range(1, len(self.groups) + 1):
            if self.may_split(end) and any(
                self.may_split(start) and self.span(start, end) & known for start in reached
            ):
                reached.add(end)
        return len(self.groups) in reached


class Figures:
    """The figures of the texts something may rest on. With `skip_names`, digits inside names
    ("B2B") and the numbering of a plan ("Week 2") are no figures."""

    def __init__(self, *texts: str, skip_names: bool = False):
        self.skip_names = skip_names
        self.values: set[str] = set()
        self.literals: set[str] = set()
        self.add(*texts)

    def _chunks(self, text: str) -> list[str]:
        text = _normal(text)
        if self.skip_names:
            return _FIGURE_CHUNK.findall(_ORDINAL.sub(" ", text))
        return _ANY_CHUNK.findall(text)

    def add(self, *texts: str) -> None:
        for text in texts:
            for chunk in self._chunks(text):
                self.literals.add(chunk)
                self.values |= _Chunk(chunk).every_value()

    def covers(self, text: str) -> bool:
        """Whether every figure of `text` is supported."""
        return all(
            chunk in self.literals or _Chunk(chunk).supported(self.values)
            for chunk in self._chunks(text)
        )
