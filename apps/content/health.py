"""Health claims that a post may not make: a promise to cure, and advice to give up a medicine.

Stems, not word forms, so that Uzbek suffixes do not hide a claim. Each sentence is read twice:
in Latin letters without apostrophes (English and Uzbek, also from Cyrillic, however the oʻ is
typed) and as it is written (Russian). Claims in other words are not found.
"""

import re

from apps.core.text import flat, latin
from apps.strategy.checks import sentences

_NEAR_CURE, _NEAR_MEDICINE = 60, 40

_DISEASE = re.compile(
    r"diabet|qand kasal|qandli|kasall(?:ik|ig)|xastali[kg]|gipertoni|saraton|qon bosim|astma|"
    r"allergi|semizli[kg]|depres|disease|illness|cancer|hypertension|\brak(?:ni|dan|ga)?\b|"
    r"\bgripp?(?:ni|dan|ga)?\b|\bshamolla(?:sh|gan)|\byotal(?:ni|dan|ga)?\b|\bflu\b|influenza|"
    r"\bcommon colds?\b|\b(?:the|a) colds?\b(?! \w)|"
    r"\bcovid|koronavirus|infe(?:ksiya|ction)|pnevmoni|pneumoni|"
    r"e[kc]z(?:ema|ima)|psoria|\bacne\b|\bakne|artrit|arthrit|revmati|rheumati|artroz|"
    r"osteopor|migren|migraine|uyqusizlik|insomnia|kamqon|anemi|gepatit|hepatit|gastrit|"
    r"\bulcers?\b|bepusht|infertil|epileps|alzheimer|alsgeymer|dementia|autis[mt]|autizm|"
    r"infarkt|heart attack|\binsult(?:ni|dan|ga)\b|\btumou?rs?\b|\bosma(?:ni|dan)\b|\bvich\b|"
    r"\bhiv\b|prostatit|varikoz|varicose|gemorro[iy]|h[ae]*morrhoid"
)
_CURE = re.compile(
    r"\bdavola(?:y|b|di|gan|ng|nadi|nib|sh(?=\w* (?:mumkin|boladi)))|\bdavolov|"
    r"\bdavo(?=\b|si\b|dir\b|sidir\b)|\bshifo(?= (?:ber|top|bol))|\bshifobaxsh|"
    r"\btuzal|\btuzat|\bxalos|\bqutul|\byoqol|\byoqot|\bcur(?:es?|ed|ing)\b|"
    r"\bheal(?:s|ed|ing)?\b|\brevers(?:es?|ed|ing)\b|\bgets? rid of\b|\beliminat|"
    r"\bremedy\b|\bbeats?\b|\bdisappear|\bvanish|\bunut(?:ing|asiz)|"
    r"qarshi[\w% ]{0,20}yechim|\botmishda qol|\byeng(?:ing|adi|asiz|ib)|\bforig"
)
_MEDICINE = re.compile(
    r"\bdori(?!xon)|insulin|tabletk|metformin|davolanish|muolaja|\bukol|medication|medicine|"
    r"\bpills?\b|\btablets?\b|treatment|\bdrugs?\b|injection|prescription"
)
_GIVE_UP = re.compile(
    r"\btashla|\btoxtat|\bbas qil|\bichmang|\bichmasa(?:ngiz)? ham|\bvoz kech|"
    r"(?:kerak|shart) ?(?:emas|yoq|mas\b|qolma|bolma)\w*|"
    r"keragi yoq|hojat (?:yoq|qolma)\w*|\bxalos|\bqutul|"
    r"\bunut(?:ing|sang|ib)|"
    r"\bstop\b(?! (?:worrying|guessing|forgetting|missing|searching|losing|juggling|counting))|"
    r"\bquit|\bskip|\bthrow(?:ing)? (?:away|out)|\bgive up|no longer need|\bforget\b|"
    r"\bditch|\bxayrlash|\bthrow \w+ \w+ (?:in|into) the (?:bin|trash)|live without|"
    r"\bno more\b|say goodbye|\bcome off\b|\bdont need|"
    r"do not need"
)
# Claims in themselves: "drug free", "dorisiz".
_FREE_OF_DISEASE = re.compile(r"diabetes[- ]free")
_FREE_OF_MEDICINE = re.compile(
    r"\b(?:dori|insulin|tabletka|ukol)(?:lar)?siz\b(?! qolma)|"
    r"(?:insulin|medication|pill|drug)[- ]free"
)

_RU_DISEASE = re.compile(
    r"диабет|болезн|заболеван|гипертон|депресс|астм|аллерг|давлени|\bрак(?:а|у|ом|е)?\b|"
    r"\bгрипп|простуд|\bкаш(?:ель|л[яеюё])|\bковид|коронавирус|инфекци|пневмони|экзем|псориа|"
    r"\bакне\b|артрит|артроз|ревмати|остеопор|мигрен|бессонниц|анеми|гепатит|гастрит|\bязв[ыуа]|"
    r"бесплоди|эпилепс|альцгеймер|деменци|аутизм|инфаркт|инсульт|опухол|\bвич\b|простатит|"
    r"варикоз|геморро"
)
_RU_CURE = re.compile(
    r"вылеч|излеч|\bлеч(?:ит|им|ат|у|ится|атся)\b|исцел|избав|побежда|победи|"
    r"средство от|лекарство от|уйдет|уходит|исчез|пройдет|проходит"
)
_RU_MEDICINE = re.compile(r"лекарств|инсулин|таблет|метформин|лечени|препарат|укол")
_RU_GIVE_UP = re.compile(
    r"прекрати|прекращ|\bброс|\bброш|перестан|отказ|откаж|забуд|забыт|выброс|выкин|"
    r"не нужн(?!\w* (?:прекращ|брос|отказ|меня|пропус))|больше не\b(?! забы| пропус)|"
    r"больше никак|без (?=таблет|лекарств|инсулин|укол)|можно не (?:пить|принимать|колоть)|"
    r"не (?:пейте|принимайте|колите)"
)

# "does not cure", "never stop", "no app can cure"; "not only cures" is no denial.
_DENIED_BEFORE = re.compile(
    r"(?:\b(?:not(?! only| just)|never|cannot|cant|dont|doesnt|isnt|wont|shouldnt|nothing|"
    r"no (?:app|tea|product|diet|one))|\bне(?! только)|\bнельзя|\bни один)\s+(?:\w+\s+){0,2}$"
)
# Uzbek denies after the stem: "davolamaydi", "toxtatmang", "toxtatib bolmaydi", "davo emas".
_DENIED_SUFFIX = re.compile(r"(?:ib|sh)?ma(?:ng|y|slik|sang|gan|sin|s\b)|m(?:ang|ay)")
_DENIED_NEXT = re.compile(r"\w*\s+(?:olmay|bolmay|emas\b|yoq\b|(?:kerak|shart|mumkin) emas)")
_STOPPING = re.compile(r"(?:toxtat|tashla)\w*\s+$")


# "toxtatish xavfli", "stopping it is dangerous": a warning against doing it, after the action.
_WARNS = re.compile(
    r"[\w ]{0,60}?(?:(?:xavfli|xatarli|dangerous|unsafe|risky|опасн\w*)(?! emas)|"
    r"(?<=dan )oldin\b)"
)


def _denied(words: str, match) -> bool:
    if _DENIED_BEFORE.search(words[max(0, match.start() - 40) : match.start()]):
        return True
    rest = words[match.end() :]
    if _WARNS.match(rest) or words[: match.start()].endswith(("before you ", "before ")):
        return True
    if _DENIED_SUFFIX.match(re.match(r"\w*", rest)[0]) or _DENIED_NEXT.match(rest):
        return True
    # "toxtatish kerak emas": there is no need to stop.
    return match[0].startswith(("kerak", "shart")) and bool(
        _STOPPING.search(words[: match.start()])
    )


def _claims(words, about, doing, near) -> bool:
    """Whether something of `about` stands near an action of `doing` that is not denied."""
    subjects = [found.span() for found in about.finditer(words)]
    return any(
        any(start - match.end() <= near and match.start() - end <= near for start, end in subjects)
        and not _denied(words, match)
        for match in doing.finditer(words)
    )


def _alone(words, pattern) -> bool:
    return any(not _denied(words, match) for match in pattern.finditer(words))


def readings(sentence: str) -> tuple[str, str]:
    """(in Latin letters without apostrophes, as written): what English and Uzbek patterns, and
    Russian ones, are matched against."""
    written = flat(sentence)
    return latin(written).replace("'", ""), written.replace("ё", "е")


def health_claims(text: str) -> list[tuple[str, str]]:
    """(code, sentence) for each sentence that promises a cure or advises giving up a medicine."""
    found = []
    for sentence in sentences(text):
        plain, written = readings(sentence)
        if (
            _claims(plain, _DISEASE, _CURE, _NEAR_CURE)
            or _claims(written, _RU_DISEASE, _RU_CURE, _NEAR_CURE)
            or _alone(plain, _FREE_OF_DISEASE)
        ):
            found.append(("cure_claim", sentence.strip()))
        if (
            _claims(plain, _MEDICINE, _GIVE_UP, _NEAR_MEDICINE)
            or _claims(written, _RU_MEDICINE, _RU_GIVE_UP, _NEAR_MEDICINE)
            or _alone(plain, _FREE_OF_MEDICINE)
        ):
            found.append(("medicine_advice", sentence.strip()))
    return found
