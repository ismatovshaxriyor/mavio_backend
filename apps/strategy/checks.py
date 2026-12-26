"""What our code can verify in generated text: no figure that nothing we know supports, and no
unconfirmed value presented as a fact."""

import re

from apps.core.text import Figures, flat

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
# A shorter value would match ordinary words.
_MIN_CLAIM = 10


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

    def text(self, value: str) -> str:
        """What is left of `value`; empty if nothing."""
        sentences = [s for s in _SENTENCE.split(value) if s.strip()]
        kept = [s for s in sentences if self._sound(s)]
        if len(kept) == len(sentences):
            return value
        self.dropped += len(sentences) - len(kept)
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
