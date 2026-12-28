"""Comparing generated text with what it claims to rest on: words and figures.

A figure can be written in several ways ("45 000", "45,000", "45 ming", "45 тыс.") and some
strings can be read in several ways ("1.500", "5 100"). A claimed figure is supported if a
sensible reading of the known texts gives it, and never otherwise. Covers English, Uzbek in the
Latin and the Cyrillic script and Russian. Number words count only directly before a
multiplier ("ikki yuz ming", "полтора миллиона"); alone they stay text.
"""

import re
import unicodedata
from decimal import Decimal, InvalidOperation

# What models change when they copy a passage. NFKC leaves all of these as they are; it does turn
# the non-breaking, thin and narrow spaces into plain ones.
_TYPOGRAPHY = str.maketrans(
    {
        # Also the ways the Uzbek oʻ and gʻ are typed.
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u02bb\u02bc\u2032\u00b4`", "'"),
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
_FIGURE_CHUNK = re.compile(rf"(?<![^\W_])(?<!\.){_CHUNK}")
# The number of a part of a plan ("Week 2", "1-hafta", "2-я неделя"): it claims nothing.
_UZ_PARTS = r"(?:hafta|kun|oy|bosqich|qadam)(?:da|dan|ga|gacha|ni|ning|si|sida|sining)?"
_RU_PARTS = (
    r"(?:недел[яиюе]|неделей|день|дн(?:я|ю|ем|ём|е)|месяц(?:а|е|у|ем)?|этап(?:а|е|у)?|"
    r"шаг(?:а|е|у)?)"
)
_UZC_ENDINGS = r"(?:та)?(?:лик)?(?:дан|гача|га|ни|нинг|да|ча|си)?"
_UZC_PARTS = r"(?:ҳафта|хафта|кун|ой|босқич|қадам)(?:да|дан|га|гача|ни|нинг|си|сида|сининг)?"
_END = r"(?!\d|[ '.,]\d)"  # the number is at most two digits and stands alone
_NOT_LETTER = r"(?![^\W\d_])"
_ORDINAL = re.compile(
    rf"\b(?:week|day|month|phase|step)s?\s+\d{{1,2}}{_END}"
    rf"|(?<![\d.,])\d{{1,2}}-{_UZ_PARTS}{_NOT_LETTER}"
    rf"|\b(?:hafta|ҳафта)\s+\d{{1,2}}{_END}"
    rf"|(?<![\d.,])\d{{1,2}}-{_UZC_PARTS}{_NOT_LETTER}"
    rf"|(?<![\d.,])\d{{1,2}}-(?:я|й|ю|е|ой|ей|ый|ая|ое|ом|м)\s+{_RU_PARTS}{_NOT_LETTER}"
    rf"|(?<!в )(?<!за )(?<!на )\b{_RU_PARTS}\s+\d{{1,2}}{_END}",
    re.IGNORECASE,
)
# Days that everybody knows by their date: which holiday it is, not a claim about the product.
# As a deadline ("8 martgacha", "до 8 марта") the date is a claim again.
_HOLIDAYS = {
    1: (r"yanvar", "январь|января|январ", "january|jan", (1, 14)),
    2: (r"fevral", "февраль|февраля|феврал", "february|feb", (14,)),
    3: (r"mart", "март|марта", "march|mar", (8, 21)),
    5: (r"may", "май|мая", "may", (9,)),
    6: (r"iyun", "июнь|июня|июн", "june|jun", (1,)),
    9: (r"sentabr|sentyabr", "сентябрь|сентября|сентябр", "september|sept|sep", (1,)),
    10: (r"oktabr|oktyabr", "октябрь|октября|октябр", "october|oct", (1,)),
    12: (r"dekabr", "декабрь|декабря|декабр", "december|dec", (8, 25, 31)),
}
_UZ_DAY = r"(?:dagi|dan|da|ga|ning|ni|даги|дан|да|га|нинг|ни)?"
_HOLIDAY = re.compile(
    r"(?<!до )(?<!по )(?<!by )(?<!until )(?<!till )(?<!before )(?:"
    + "|".join(
        rf"(?<![\d.,])(?:{days})[- ](?:{uz}|{ru}|{en}){_UZ_DAY}(?![^\W\d_])(?! (?:gacha|гача))"
        rf"|\b(?:{en})\.? (?:{days})(?:st|th)?(?![\d%]|[.,]\d)"
        for uz, ru, en, numbers in _HOLIDAYS.values()
        for days in ["|".join(map(str, numbers))]
    )
    + ")",
    re.IGNORECASE,
)
# A multiplier directly after a figure. "m" alone is metres, so only a capital M is a million.
_UZ_ENDINGS = r"(?:ta)?(?:lik)?(?:dan|gacha|ga|ni|ning|da|cha|si)?"
_RU_ENDINGS = r"(?:а|ов|у|ом|ам|ами|ах|е)?"
_MULTIPLIERS = {
    10**3: rf"thousands?|ming{_UZ_ENDINGS}|минг{_UZC_ENDINGS}|тыс(?:яч(?:а|и|у|е|ам|ами|ах|ей)?)?",
    10**6: rf"millions?|(?:million|mln){_UZ_ENDINGS}|(?:млн|миллион){_UZC_ENDINGS}|"
    rf"миллион{_RU_ENDINGS}",
    10**9: rf"billions?|bn|(?:milliard|mlrd){_UZ_ENDINGS}|(?:млрд|миллиард){_UZC_ENDINGS}|"
    rf"миллиард{_RU_ENDINGS}",
}
_WORDS = "|".join(f"(?P<x{factor}>{words})" for factor, words in _MULTIPLIERS.items())
_MULTIPLIER = re.compile(rf"(?:(?P<k>[kK])|(?P<m>M)|[ -]?(?i:{_WORDS})){_NOT_LETTER}")
# No single number has more digit groups; it also bounds the work on long columns of figures.
_MAX_GROUPS = 8


# Number words by rank; a number is at most one of each, from the largest down.
_HUNDREDS, _TENS, _UNITS, _HALF = 3, 2, 1, 0


def _ranked(rank, **words):
    return {word: (value, rank) for word, value in words.items()}


_NUMBER_WORDS = {
    **_ranked(_UNITS, bir=1, ikki=2, uch=3, besh=5, olti=6, yetti=7, sakkiz=8),
    **{"to'rt": (4, _UNITS), "to'qqiz": (9, _UNITS), "o'n": (10, _TENS)},
    **_ranked(_TENS, yigirma=20, qirq=40, ellik=50, oltmish=60, yetmish=70, sakson=80),
    **{"o'ttiz": (30, _TENS), "to'qson": (90, _TENS), "yarim": (0.5, _HALF)},
    **_ranked(_UNITS, бир=1, икки=2, уч=3, тўрт=4, беш=5, олти=6, етти=7, саккиз=8, тўққиз=9),
    **_ranked(_TENS, ўн=10, йигирма=20, ўттиз=30, қирқ=40, эллик=50, олтмиш=60, етмиш=70),
    **_ranked(_TENS, саксон=80, тўқсон=90),
    "ярим": (0.5, _HALF),
    **_ranked(_UNITS, один=1, одна=1, два=2, две=2, три=3, четыре=4, пять=5, шесть=6, семь=7),
    **_ranked(_UNITS, восемь=8, девять=9),
    **_ranked(_TENS, десять=10, двадцать=20, тридцать=30, сорок=40, пятьдесят=50),
    **_ranked(_TENS, шестьдесят=60, семьдесят=70, восемьдесят=80, девяносто=90),
    **_ranked(_HUNDREDS, сто=100, двести=200, триста=300, четыреста=400, пятьсот=500),
    **_ranked(_HUNDREDS, шестьсот=600, семьсот=700, восемьсот=800, девятьсот=900),
    "полтора": (1.5, _UNITS),
    "полторы": (1.5, _UNITS),
}
# "yuz" multiplies the unit before it: "ikki yuz".
_HUNDRED = ("yuz", "юз")
_WORD_RUN = re.compile(
    r"(?i)(?<![\w'])(?:(?:"
    + "|".join(sorted([*_NUMBER_WORDS, *_HUNDRED], key=len, reverse=True))
    + r")[ -]){1,6}(?=(?:"
    + "|".join(_MULTIPLIERS.values())
    + r")(?![^\W\d_]))"
)


def _value(words) -> float | None:
    """What the words say as one number, or None if they are not one."""
    total, below = 0, _HUNDREDS + 1
    for index, word in enumerate(words):
        if word in _HUNDRED:
            # Only first, or right after one unit.
            if index == 0:
                total, below = 100, _HUNDREDS
            elif index == 1 and _NUMBER_WORDS.get(words[0], (0, 0))[1] == _UNITS:
                total, below = total * 100, _HUNDREDS
            else:
                return None
            continue
        value, rank = _NUMBER_WORDS[word]
        before_hundred = index + 1 < len(words) and words[index + 1] in _HUNDRED
        if rank >= below and not before_hundred:
            return None
        total += value
        below = rank
    return total


def _digits(match) -> str:
    # After a figure the words are part of a larger number ("2 yuz ming"): left as they are.
    if match.string[: match.start()].rstrip(" -")[-1:].isdigit():
        return match[0]
    words = match[0].casefold().replace("-", " ").split()
    # The longest end of the run that reads as one number: "besh olti ming" says six thousand.
    for start in range(len(words)):
        total = _value(words[start:])
        if total is not None:
            kept = match[0].split()[:start] if start else []
            return " ".join([*kept, f"{total:g}"]) + " "
    return match[0]


# "09:00" is "9", "09:30" is "9:30": the same time of day.
_FULL_HOUR = re.compile(r"(?<![\d:])0?(\d{1,2}):00(?![\d:])")
_EARLY_HOUR = re.compile(r"(?<![\d:])0(\d:\d\d)(?![\d:])")


def _normal(text: str) -> str:
    # Before as well: NFKC would turn a typed accent into a space and a mark.
    return unicodedata.normalize("NFKC", text.translate(_TYPOGRAPHY)).translate(_TYPOGRAPHY)


def flat(text: str) -> str:
    """For comparing only: what is stored stays as it was."""
    return " ".join(_normal(text).split()).casefold()


# Uzbek is also written in Cyrillic. One mapping, so that patterns written for the Latin script
# hold for it too. Russian comes out as nonsense by it, so Russian patterns read the original.
_CYRILLIC = str.maketrans(
    {
        **dict(
            zip(
                "абвгдёжзийклмнопрстуфх",
                [
                    "a",
                    "b",
                    "v",
                    "g",
                    "d",
                    "yo",
                    "j",
                    "z",
                    "i",
                    "y",
                    "k",
                    "l",
                    "m",
                    "n",
                    "o",
                    "p",
                    "r",
                    "s",
                    "t",
                    "u",
                    "f",
                    "x",
                ],
                strict=True,
            )
        ),
        **dict(
            zip(
                "цчшщыэюяўқғҳ",
                ["ts", "ch", "sh", "sh", "i", "e", "yu", "ya", "o'", "q", "g'", "h"],
                strict=True,
            )
        ),
        "ъ": "'",
        "ь": "",
    }
)
# "е" is "ye" at the start of a word and after a vowel.
_YE = re.compile(r"(?<![^\W\d_])е|(?<=[аеёиоуэюяў])е")


def latin(text: str) -> str:
    """For comparing only, of a `flat` text."""
    return _YE.sub("ye", text).replace("е", "e").translate(_CYRILLIC)


_CYRILLIC_WORD = re.compile(r"[а-яёўқғҳ]+", re.IGNORECASE)


def _latin_word(match) -> str:
    word = match[0]
    written = latin(word.lower())
    if len(word) > 1 and word.isupper():
        return written.upper()
    return written[:1].upper() + written[1:] if word[0].isupper() else written


def to_latin(text: str) -> str:
    """Uzbek Cyrillic words in Latin letters, capitals kept. Only for Uzbek text."""
    return _CYRILLIC_WORD.sub(_latin_word, text)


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


def _number(value: Decimal) -> str:
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _times(values, factor: int) -> set[str]:
    found = set()
    for value in values:
        try:
            found.add(_number(Decimal(value) * factor))
        except InvalidOperation:
            pass  # a date or a version has no multiple
    return found


class _Chunk:
    """Digit groups as written, with the multiplier that follows them, if any."""

    def __init__(self, text: str, factor: int = 1):
        self.text, self.factor = text, factor
        parts = re.split(r"([ '.,])", text)
        self.groups, self.separators = parts[::2], parts[1::2]
        kinds = set(self.separators)
        # "10,20,30" lists numbers, "04.01.2027" holds a year.
        self.listed = len(self.separators) > 1 and (
            (kinds == {","} and not _thousands(self.groups, self.separators))
            or (kinds == {"."} and any(len(group) == 4 for group in self.groups))
        )

    @property
    def key(self):
        return self.text, self.factor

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
        values = _readings(self.groups[start:end], self.separators[start : end - 1])
        # The multiplier belongs to the last number: "5 million" does not hold a 5.
        if self.factor != 1 and end == len(self.groups):
            return _times(values, self.factor)
        return values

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


class _Sum:
    """One amount said with several multipliers: "1 million 200 ming"."""

    def __init__(self, first, second: _Chunk):
        self.values = {
            _number(Decimal(a) + Decimal(b))
            for a in first.every_value()
            for b in second.every_value()
        }
        self.key = (first.key, second.key)
        self.factor = second.factor

    def every_value(self) -> set[str]:
        return self.values

    def supported(self, known: set[str]) -> bool:
        return bool(self.values & known)


def _factor(match) -> int:
    if match is None:
        return 1
    if match["k"]:
        return 10**3
    if match["m"]:
        return 10**6
    return next(factor for factor in _MULTIPLIERS if match[f"x{factor}"])


def _figures(text: str, pattern) -> list:
    found = []  # (start, end, chunk)
    for match in pattern.finditer(text):
        multiplier = _MULTIPLIER.match(text, match.end())
        end = multiplier.end() if multiplier else match.end()
        found.append((match.start(), end, _Chunk(match[0], _factor(multiplier))))
    figures, last_end = [], 0
    for index, (start, end, chunk) in enumerate(found):
        following = found[index + 1] if index + 1 < len(found) else None
        # "10-20 ming": both ends of a range are thousands.
        if chunk.factor == 1 and following and text[end : following[0]].strip() == "-":
            chunk = _Chunk(chunk.text, following[2].factor)
        chunk.shown = text[start : end + (text[end : end + 1] == "%")].strip()
        previous = figures[-1] if figures else None
        if previous and 1 < chunk.factor < previous.factor and not text[last_end:start].strip():
            figures[-1] = _Sum(previous, chunk)
            figures[-1].shown = f"{previous.shown} {chunk.shown}"
        else:
            figures.append(chunk)
        last_end = end
    return figures


class Figures:
    """The figures of the texts something may rest on. With `skip_names`, digits inside names
    ("B2B"), the numbering of a plan ("Week 2") and the dates of holidays are no figures."""

    def __init__(self, *texts: str, skip_names: bool = False):
        self.skip_names = skip_names
        self.values: set[str] = set()
        self.literals: set = set()
        self.add(*texts)

    def _read(self, text: str) -> list:
        text = _EARLY_HOUR.sub(r"\1", _FULL_HOUR.sub(r"\1", _normal(text)))
        text = _WORD_RUN.sub(_digits, text)
        if self.skip_names:
            return _figures(_HOLIDAY.sub(" ", _ORDINAL.sub(" ", text)), _FIGURE_CHUNK)
        return _figures(text, _ANY_CHUNK)

    def add(self, *texts: str) -> None:
        for text in texts:
            for figure in self._read(text):
                self.literals.add(figure.key)
                self.values |= figure.every_value()

    def uncovered(self, text: str) -> list[str]:
        """The figures of `text` that are not supported, as they are written."""
        return [
            figure.shown
            for figure in self._read(text)
            if figure.key not in self.literals and not figure.supported(self.values)
        ]

    def covers(self, text: str) -> bool:
        """Whether every figure of `text` is supported."""
        return not self.uncovered(text)
