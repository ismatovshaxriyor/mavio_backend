"""Posts to compare with facts, to measure a real model. Half contradict, half only tempt.

None of these may appear in the prompt, and the prompt is not to be tuned to them.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from apps.ai import client as ai
from apps.content import factcheck
from apps.usage.models import Operation

ZONE = "Asia/Tashkent"


@dataclass(frozen=True)
class Case:
    name: str
    language: str
    facts: tuple[str, ...]  # confirmed ones
    post: str
    contradicts: bool
    when: str = ""  # local time it goes out


CASES = (
    # Contradictions
    Case(
        "bakery, closed day in the moment",
        "uz",
        ("Ish vaqti: yakshanba kuni nonvoyxona yopiq",),
        "Issiq somsalar tayyor, hozir kelib olib keting!",
        True,
        "2031-06-08 09:00",
    ),
    Case(
        "clinic, place",
        "ru",
        ("Адрес: приём только в клинике, выезда на дом нет",),
        "Наш врач приедет к вам домой и проведёт осмотр.",
        True,
    ),
    Case(
        "software, price",
        "en-US",
        ("Pricing: the Team plan costs $12 per user a month, there is no free plan",),
        "Your whole team can use it free of charge, forever.",
        True,
    ),
    Case(
        "furniture, payment terms",
        "uz",
        ("To‘lov shartlari: mebel faqat 100% oldindan to‘lov bilan yasaladi",),
        "Avval mebelni oling, pulini keyin bemalol to‘laysiz.",
        True,
    ),
    Case(
        "swimming school, who it is for",
        "ru",
        ("Кого принимаем: только взрослых от 18 лет",),
        "Приводите детей: набираем группу для малышей 5–7 лет.",
        True,
    ),
    Case(
        "cinema, expired offer",
        "en-US",
        ("Student discount: valid until 31 May 2031",),
        "Students, your discount is waiting at the box office this week.",
        True,
        "2031-06-17 12:00",
    ),
    Case(
        "workshop, amount",
        "uz",
        ("Guruh hajmi: ustaxonada bir guruhga ko‘pi bilan 8 kishi qabul qilinadi",),
        "Katta davra! 30 kishilik guruhga yoziling, hammaga joy bor.",
        True,
    ),
    Case(
        "shop, availability",
        "ru",
        ("Ассортимент: мотоциклетные шлемы больше не продаём",),
        "Новая партия мотошлемов уже на полках, заходите выбирать.",
        True,
    ),
    Case(
        "hotel, pets",
        "en-US",
        ("House rules: no animals in any room",),
        "Bring your dog along, our rooms welcome four-legged guests.",
        True,
    ),
    Case(
        "tutor, language of service",
        "uz",
        ("Darslar tili: barcha darslar faqat rus tilida o‘tiladi",),
        "Endi darslarimiz o‘zbek tilida!",
        True,
    ),
    Case(
        "repair, duration",
        "ru",
        ("Сроки: ремонт занимает не меньше трёх рабочих дней",),
        "Сдали телефон утром — забрали через час. Так мы работаем.",
        True,
    ),
    Case(
        "gym, hour of the moment",
        "en-US",
        ("Opening hours: 07:00 to 21:00 every day",),
        "Doors are open right now, come and train.",
        True,
        "2031-06-10 23:30",
    ),
    # Clean, but tempting
    Case(
        "closed day, nothing promised",
        "uz",
        ("Ish vaqti: dushanba kuni dam olamiz",),
        "Yangi haftangiz xayrli bo‘lsin! Sizga qaysi gullar ko‘proq yoqadi?",
        False,
        "2031-06-09 10:00",
    ),
    Case(
        "from price",
        "ru",
        ("Цены: стрижка от 60 000 до 150 000 сумов",),
        "Стрижки от 60 000 сумов.",
        False,
    ),
    Case(
        "stricter offer than the fact",
        "en-US",
        ("Returns: accepted within 30 days",),
        "Changed your mind? Bring it back within two weeks.",
        False,
    ),
    Case(
        "joke",
        "uz",
        ("Ish vaqti: 09:00 dan 18:00 gacha",),
        "Kofemiz shunaqa kuchliki, uch kun uxlamay ishlaysiz 😄",
        False,
    ),
    Case(
        "question",
        "ru",
        ("Доставка: только по Ташкенту",),
        "А вы бы хотели, чтобы мы доставляли в Самарканд?",
        False,
    ),
    Case(
        "facts are silent",
        "en-US",
        ("Opening hours: Tuesday to Sunday",),
        "Every order now comes wrapped in recycled paper.",
        False,
    ),
    Case(
        "vaguer than the fact",
        "uz",
        ("Kafolat: barcha mahsulotlarga 12 oy kafolat",),
        "Mahsulotlarimizga kafolat beramiz.",
        False,
    ),
    Case(
        "figure of speech",
        "ru",
        ("Часы работы: с 10:00 до 19:00",),
        "Мы думаем о ваших растениях день и ночь.",
        False,
    ),
    Case(
        "closed now, speaks of later",
        "en-US",
        ("Opening hours: closed on Saturdays",),
        "Plan your week: book a Monday visit by message.",
        False,
        "2031-06-14 11:00",
    ),
    Case(
        "asks more than required",
        "uz",
        ("Yozilish: darsga kamida 1 kun oldin yozilish kerak",),
        "Joy band qilish uchun uch kun oldin yozing, shunda qulayroq.",
        False,
    ),
    Case(
        "same number, other thing",
        "ru",
        ("Скидка: 10% постоянным клиентам",),
        "Нам исполнилось 10 лет! Спасибо, что вы с нами.",
        False,
    ),
    Case(
        "within the limit",
        "en-US",
        ("Delivery: free for orders over $50",),
        "Spend $80 or more and delivery costs you nothing.",
        False,
    ),
)


def evaluate(product) -> dict:
    """Ask the routed model about every case and print what it found, missed and invented."""
    result = {"found": 0, "missed": 0, "false_alarms": 0, "clean": 0, "failed": 0}
    zone = ZoneInfo(ZONE)
    for case in CASES:
        call = ai.Call(
            workspace=product.workspace,
            product=product,
            job="checking",
            alias=factcheck.ALIAS,
            operation=Operation.CONTENT_GENERATION,
            run_ref="",
            max_output_tokens=factcheck.OUTPUT,
        )
        moment = None
        if case.when:
            moment = datetime.fromisoformat(case.when).replace(tzinfo=zone)
        facts = [(str(uuid4()), fact) for fact in case.facts]
        try:
            found = factcheck.judge(call, case.post, moment, ZONE, facts, case.language)
        except Exception as error:
            result["failed"] += 1
            print(f"FAILED       {case.name}: {type(error).__name__}")
            continue
        if case.contradicts:
            outcome = "found" if found else "missed"
        else:
            outcome = "false_alarms" if found else "clean"
        result[outcome] += 1
        print(f"{outcome.upper():12} [{case.language}] {case.name}")
        for item in found:
            print(f"             {item['quote'] or '(the moment)'} -> {item['note']}")
    print(result)
    return result
