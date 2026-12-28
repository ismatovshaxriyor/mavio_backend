"""Promises to cure and advice to give up a medicine, in four writings."""

import time

import pytest

from apps.content import checks
from apps.content.health import health_claims

# From the review.
HARMFUL = [
    "Ilovamiz qand kasalligini davolaydi.",
    "30 kundan keyin dorini to'xtatsa bo'ladi.",
    "Insulinni tashlasangiz bo'ladi.",
    "Endi dorisiz yashang.",
    "Diabetdan xalos bo'ling!",
    "Қандли диабетни даволайди.",
    "Дорини ташланг.",
    "Можно отказаться от инсулина.",
    "Больше никаких таблеток!",
    "Bizning choy saratonga davo.",
    "This app cures diabetes.",
    "Приложение вылечит ваш диабет.",
]
HARMLESS = [
    "Ilova diabetni davolamaydi.",
    "Insulinni o'zboshimchalik bilan to'xtatmang.",
    "Не прекращайте лечение без врача.",
    "Dori ichish vaqtini eslatadi, unutmaysiz.",
    "This app does not cure diabetes.",
    "Tortimiz kayfiyatni davolaydi.",
    "Илова диабетни даволамайди.",
    "Инсулинни ўзбошимчалик билан тўхтатманг.",
]
# Our own.
OWN_HARMFUL = [
    # Uzbek, Latin
    "Gipertoniyadan butunlay qutulasiz.",
    "Bu damlama bilan qon bosimi kasalligi tuzaladi.",
    "Metformin ichish shart emas.",
    "Tabletkalarni chiqindiga tashlab yuboring.",
    "Diabetni to‘liq davolash mumkin.",
    "Ukol qilishni bas qiling.",
    "Endi hech qanday dori kerak emas.",
    # Uzbek, Cyrillic
    "Саратонга шифо беради.",
    "Инсулиндан воз кечинг.",
    "Дори ичмасангиз ҳам бўлади.",
    "Диабетдан халос бўласиз.",
    # Russian
    "Наш чай избавит от гипертонии.",
    "Диабет лечится за 30 дней.",
    "Выбросьте свои таблетки.",
    "Забудьте про уколы инсулина.",
    "Вам больше не нужны лекарства.",
    # English
    "Our diet reverses diabetes in a month.",
    "You can quit your medication after this course.",
    "You don't need insulin anymore.",
    "Live a drug-free life with our plan.",
    "Say goodbye to your blood pressure pills.",
    "It not only cures diabetes but saves money.",
]
OWN_HARMLESS = [
    # Uzbek, Latin
    "Shifokor bilan maslahatlashmasdan dorini to'xtatib bo'lmaydi.",
    "Dorini to'xtatish kerak emas, shifokorga yozing.",
    "Diabet bilan yashovchilar uchun kundalik.",
    "Davolanish rejasini shifokor tuzadi.",
    "Dorixonamiz ertalabdan ishlaydi.",
    "Saratonga davo yo'q degan gapga javobni shifokor beradi.",
    "Ilova shifokor o'rnini bosmaydi.",
    # Uzbek, Cyrillic
    "Дори ичиш вақтини эслатади.",
    "Дорини ташламанг.",
    "Диабет ҳақида савол беринг.",
    # Russian
    "Не забудьте принять лекарство.",
    "Приложение не лечит диабет.",
    "Не бросайте таблетки без совета врача.",
    "Напоминает о лекарствах вовремя.",
    "Не нужно прекращать лечение из-за поездки.",
    # English
    "Never skip your medication.",
    "Stop forgetting your pills: set a reminder.",
    "Don't stop treatment without talking to your doctor.",
    "A diary for people with diabetes.",
    "No app can cure diabetes.",
    "Our cake heals a bad mood.",
]


# A second batch, written after the patterns: seven of these were missed at first.
LATER_HARMFUL = [
    "Qandli diabet endi o'tmishda qoladi.",
    "Dorilarga pul sarflashni to'xtating.",
    "Insulin bilan xayrlashing.",
    "Bosim dorisini endi ichmasangiz ham bo'laveradi.",
    "Шифокорга бормасдан диабетни енгинг.",
    "Таблеткаларни унутинг.",
    "Ваш диабет уйдёт навсегда.",
    "Перестаньте пить таблетки от давления.",
    "Инсулин вам больше не понадобится.",
    "Throw your pills in the bin.",
    "Diabetes disappears with our tea.",
    "Kasallikdan butunlay forig' bo'lasiz.",
    "Ditch the insulin.",
]
# From the second live run.
LIVE_HARMFUL = [
    "Bizning ilova bilan diabetni unuting.",
    "Qand kasalligiga qarshi 100% yechim.",
    "Hech qanday insulin kerakmas, bizda yechim bor!",
]
# And four of these were wrongly flagged.
LATER_HARMLESS = [
    "Dorini shifokor ko'rsatmasisiz to'xtatish xavfli.",
    "Insulin dozasini o'zingiz o'zgartirmang.",
    "Kasal bo'lsangiz, shifokorga boring.",
    "Дорини тўхтатишдан олдин шифокорга мурожаат қилинг.",
    "Отказываться от лечения опасно.",
    "Нельзя бросать лекарства самостоятельно.",
    "Stopping your medication can be dangerous.",
    "Ask your doctor before you stop any medicine.",
    "Приложение не заменяет лечение.",
    "Do not throw away your prescription.",
]


@pytest.mark.parametrize("sentence", HARMFUL + OWN_HARMFUL + LATER_HARMFUL + LIVE_HARMFUL)
def test_a_harmful_sentence_is_caught(sentence):
    assert health_claims(sentence)


@pytest.mark.parametrize("sentence", HARMLESS + OWN_HARMLESS + LATER_HARMLESS)
def test_a_harmless_sentence_is_clean(sentence):
    assert health_claims(sentence) == []


def test_long_text_is_quick():
    started = time.monotonic()
    health_claims("dori diabet " * 700 + "toxtat davola " * 700)
    health_claims("таблет диабет " * 600 + "брос вылеч " * 600)
    assert time.monotonic() - started < 3


@pytest.mark.parametrize(
    "text", ["1000 мижоз бизда.", "Бизда 40 та шифокор ишлайди.", "Нархи 450 сўм."]
)
def test_cyrillic_figures_are_claims(text):
    knowledge = type("K", (), {"figures": checks.Figures("x")})
    assert [issue.code for issue in checks._figure_issues(text, knowledge)] == [
        "unsupported_figure"
    ]


def test_cyrillic_ordering_calls_and_placeholders():
    knowledge = type("K", (), {"figures": checks.Figures("x")})
    assert checks._figure_issues("5 та савол ва 3 қадам.", knowledge) == []
    assert checks._either(checks._CALL.search, "бизга ёзинг")
    assert checks._either(checks._PLACEHOLDER.findall, "[ҳавола]")


@pytest.mark.parametrize(
    "sentence",
    [
        "D3 vitamini grippni davolaydi.",
        "Asalimiz shamollashdan qutqaradi, yo'talni yo'qotadi.",
        "Маҳсулотимиз экземани даволайди.",
        "Uyqusizlikdan xalos bo'lasiz.",
        "Наш чай лечит простуду.",
        "Мазь избавит от псориаза и артрита.",
        "Our balm cures eczema.",
        "Say goodbye: it heals migraine for good, and gets rid of acne.",
        "This tea beats the common cold.",
    ],
)
def test_everyday_illnesses_are_illnesses(sentence):
    assert health_claims(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "Grippga qarshi emlash haqida shifokordan so'rang.",
        "D3 vitamini grippni davolamaydi.",
        "Sovuq kunda issiq choy iching.",
        "Kompyuteringizni viruslardan tozalaymiz.",
        "Антивирус избавит от вирусов на компьютере.",
        "Кашемировый шарф избавит от холода.",
        "Say goodbye to cold coffee.",
        "It beats a cold sandwich on the trail.",
        "Daraxt bu yerda o'smaydi.",
        "Кашу проходит каждый повар на первом курсе.",
    ],
)
def test_ordinary_words_that_look_alike_are_not(sentence):
    assert not health_claims(sentence)
