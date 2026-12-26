"""What our code can verify in generated text: no figure that nothing we know supports, and no
unconfirmed value presented as a fact."""

import re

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
        before, after = text[start : boundary.start()], text[boundary.end() :]
        if "\n" not in boundary[0] and after:
            # A sentence does not begin with a small letter.
            if after[0].islower():
                continue
            if _ABBREVIATION.search(before) and not (after[:1].isupper() and after[1:2].islower()):
                continue
        found.append(before)
        start = boundary.end()
    found.append(text[start:])
    return [sentence for sentence in found if sentence.strip()]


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
