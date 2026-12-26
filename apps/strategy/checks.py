"""What our code can verify in generated text: no figure that nothing we know supports, and no
unconfirmed value presented as a fact."""

import re
import unicodedata

from apps.core.text import Figures, flat

_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
# Their full stop does not end a sentence: "45 тыс. so'm" must stay with its figure.
_ABBREVIATION = re.compile(
    r"\b(?:тыс|млн|млрд|руб|долл|сум|mln|mlrd|approx|e\.g|i\.e|см|им)\.$", re.IGNORECASE
)
# A shorter value would match ordinary words.
_MIN_CLAIM = 10


def sentences(text: str) -> list[str]:
    found, start = [], 0
    for boundary in _BOUNDARY.finditer(text):
        # Only what is looked at: a source's text can be very long.
        before = text[max(start, boundary.start() - 12) : boundary.start()]
        after = text[boundary.end() : boundary.end() + 2]
        if "\n" not in boundary[0] and after:
            # A sentence does not begin with a small letter.
            if after[0].islower():
                continue
            if _ABBREVIATION.search(before) and not (after[:1].isupper() and after[1:2].islower()):
                continue
        found.append(text[start : boundary.start()])
        start = boundary.end()
    found.append(text[start:])
    return [sentence for sentence in found if sentence.strip()]


# "3 posts", "the first 2 weeks", "30 kun": how much to plan, not a claim about anything.
_QUANTITY = re.compile(
    r"(?<![\d.,])\d{1,2}(?:\s*-\s*\d{1,2})?[ -]?(?:ta\s+)?"
    r"(?:posts?|weeks?|days?|months?|tasks?|times (?:a|per)|post\w*|hafta\w*|kun\w*|oylik|oy|"
    r"vazifa\w*|пост\w*|недел\w*|день|дн\w*|месяц\w*|задач\w*)(?![^\W\d_])",
    re.IGNORECASE,
)


def quantities(text: str) -> list[str]:
    return _QUANTITY.findall(text)


# Whether a sentence itself says that something is not so, not yet or no longer.
_DENIES = re.compile(
    r"\b(?:not|no|never|without|only|planned|yet|soon|ended|cannot|cancel\w*|emas|faqat|"
    r"не|нет|без|только|пока|ни)\b|n't\b|yo'q|\breja|\bbekor|\btuga(?:di|gan)|"
    r"(?<=\w\w)(?:maydi|maydigan|maymiz|mayman|masdan|magan|masligi)\b|"
    r"\b(?:планир|отмен|заверш)"
)
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*")
_COMMON = frozenset(
    "about after also been does from have into more than that their them there these they this "
    "with will your every what when which while uchun bilan yoki ham для это что как или".split()
)


def _stems(text: str, ignored=frozenset()) -> tuple[set[str], set[str]]:
    """(stems of the telling words, those that are names such as "iPhone")."""
    stems, names = set(), set()
    for word in _WORD.findall(unicodedata.normalize("NFKC", text)):
        folded = flat(word)
        name = any(letter.isupper() for letter in word[1:]) and not word.isupper()
        if (len(folded) < 4 and not name) or folded in _COMMON:
            continue
        stem = folded[:5]
        if stem not in ignored:
            stems.add(stem)
            if name:
                names.add(stem)
    return stems, names


def contradictions(texts, limitations, *, product="") -> list[tuple[str, str]]:
    """(sentence, limitation) pairs a person should look at: the sentence speaks of what the
    limitation speaks of and denies nothing. A contradiction in other words is not found, and a
    pair found need not be one, so nothing is removed because of it."""
    ignored = _stems(product)[0]
    told = [(limitation, *_stems(limitation, ignored)) for limitation in limitations]
    found = []
    for text in texts:
        for sentence in sentences(text):
            if _DENIES.search(flat(sentence)):
                continue
            stems, names = _stems(sentence, ignored)
            for limitation, others, other_names in told:
                shared = stems & others
                if len(shared) >= 2 or shared & (names | other_names):
                    found.append((sentence.strip(), limitation))
                    break
    return list(dict.fromkeys(found))


def strings(value) -> list[str]:
    """Every text inside a JSON value."""
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value
    if not isinstance(items, str) and hasattr(items, "__iter__"):
        return [text for item in items for text in strings(item)]
    return []


class Verifier:
    """Removes sentences that state a figure outside `allowed` or repeat an unconfirmed value.
    `dropped` counts them."""

    def __init__(self, allowed: Figures, unconfirmed=()):
        self.allowed = allowed
        self.claims = [flat(v) for v in unconfirmed if len(flat(v)) >= _MIN_CLAIM]
        self.dropped = 0

    def _sound(self, sentence: str) -> bool:
        words = flat(sentence)
        return self.allowed.covers(sentence) and not any(c in words for c in self.claims)

    def unsupported(self, value: str) -> int | None:
        """The number of the first sentence that would be removed."""
        for number, sentence in enumerate(sentences(value), start=1):
            if not self._sound(sentence):
                return number
        return None

    def text(self, value: str) -> str:
        """What is left of `value`; empty if nothing."""
        parts = sentences(value)
        kept = [s for s in parts if self._sound(s)]
        if len(kept) == len(parts):
            return value
        self.dropped += len(parts) - len(kept)
        return " ".join(kept)

    def texts(self, values) -> list[str]:
        return [text for text in map(self.text, values) if text]

    def item(self, value: dict, *fields) -> dict | None:
        """`value` with its `fields` checked; None if one of them has nothing left."""
        cleaned = dict(value)
        for field in fields:
            cleaned[field] = self.text(value[field])
            if not cleaned[field]:
                return None
        return cleaned
