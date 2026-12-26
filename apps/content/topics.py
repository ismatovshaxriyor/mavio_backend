"""Subjects a reader could be harmed by relying on. Their words ask a person to read closely;
they judge nothing, and the lists are short on purpose.
"""

import re

from apps.content import health
from apps.core.text import flat
from apps.strategy.checks import sentences

# topic: (English and Uzbek, matched in Latin letters without apostrophes; Russian)
_WORDS = {
    "health": (
        f"{health._DISEASE.pattern}|{health._MEDICINE.pattern}|soglig|soglom|\\bdavo(?!m)|ogriq|"
        r"immun|bosimni|ozdir|health|\bpain(?!t)|weight loss|blood pressure",
        f"{health._RU_DISEASE.pattern}|{health._RU_MEDICINE.pattern}|"
        r"здоров(?!о\b)|\bбол(?:ь|и|ям|ей)\b|иммун|похуде",
    ),
    "money": (
        r"daromad|sof foyda|foyda (?:ol|qil|kor)|sarmoya|investi|kredit|\bqarz|pul ishla|income|"
        r"profit|invest|\bloan|interest rate|\bearn",
        r"доход|прибыл|инвест|кредит|\bзайм(?:а|ы|ов)?\b|процентн|заработ|вклад|ипотек",
    ),
    "promise": (
        r"kafolat|100 ?%|eng yaxshi|1[- ]?raqamli|guarantee|the best|"
        r"\bno\. ?1\b|#1\b|never fail",
        r"гарант|100 ?%|сам\w+ лучш|лучш\w+ (?:в|на)\b|номер один|№ ?1",
    ),
    "comparison": (
        r"raqobatchi|boshqa\w*(?: \w+)? ?dan (?:yaxshi|arzon|sifatli)|competitor|"
        r"than (?:others|other)|unlike other",
        r"конкурент|чем у других|(?:лучше|дешевле) (?:чем )?(?:у )?других|в отличие от других",
    ),
    "legal": (
        r"litsenziya|sertifikat|ruxsatnoma|guvohnoma|rasman|davlat standart|licen[sc]|certifi|"
        r"\bpermit|officially|approved|accredit",
        r"лицензи|сертифи|разрешени|официальн|одобрен",
    ),
}
_PATTERNS = {
    topic: (re.compile(latin), re.compile(russian)) for topic, (latin, russian) in _WORDS.items()
}
# A confirmed fact that literally says it settles these; the others are read whatever is known.
_SETTLED_BY_A_FACT = ("promise", "legal")


def _speaks_of(topic: str, text: str) -> bool:
    plain, written = health.readings(text)
    latin, russian = _PATTERNS[topic]
    return bool(latin.search(plain) or russian.search(written))


def _stated(topic: str, sentence: str, confirmed) -> bool:
    said = flat(sentence).strip(" .!?")
    return any(
        said in value or (value in said and _speaks_of(topic, value))
        for value in (flat(fact).strip(" .!?") for fact in confirmed)
    )


def sensitive(text: str, *, confirmed=(), competitors=()) -> dict[str, str]:
    """{topic: the first sentence of `text` that speaks of it}."""
    found = {}
    named = [re.compile(rf"(?<!\w){re.escape(flat(name))}(?!\w)") for name in competitors]
    for sentence in sentences(text):
        for topic in _PATTERNS:
            if topic in found:
                continue
            if not (
                _speaks_of(topic, sentence)
                or (topic == "comparison" and any(n.search(flat(sentence)) for n in named))
            ):
                continue
            if topic in _SETTLED_BY_A_FACT and _stated(topic, sentence, confirmed):
                continue
            found[topic] = sentence.strip()
    return found
