"""What our own code writes into generated content, in each content language.

A key is one sentence or name; every language has every key (a test checks it).
"""

from apps.core.choices import Language

_TEXTS = {
    Language.EN_US: {
        "no_baseline": "Current results are not measured yet, so no baseline is known.",
        "target_note": "The {target} target for {name} is a planning goal, not a guaranteed "
        "outcome.",
        "illustrative": "The {target} target for {name} is an illustrative assumption of Mavio.",
        "social_proof": "Social proof posts may only use customer quotes or case studies that are "
        "confirmed in Product Intelligence.",
        "image_illustration": "This picture is an illustration made by AI, not a photo of the "
        "real thing.",
        "image_needs_photo": "This needs a real photo, so nothing was drawn. Upload a photo of "
        "your own.",
        "image_words": "Read the words in the picture: they are not checked like the text of "
        "the post.",
        "left_out": "Statements that nothing confirmed supports were left out.",
        "unconfirmed": "Not confirmed in Product Intelligence, so only assumed: {labels}.",
        "limitations_unconfirmed": "Limitations that nobody has confirmed yet were respected. "
        "Review them in Product Intelligence.",
        "request_figures": "Nothing confirms these figures from your request, so they were not "
        "used: {figures}. If one is true and needed, add it as a fact and confirm it.",
        "not_supported": "Nothing confirmed supports it.",
        "not_done": "Not done: {asked} — {why}",
        "check_limitation": "Check against the limitation “{limitation}”: “{sentence}”",
        "objective.grow_signups": "Grow signups",
        "objective.community_awareness": "Build community awareness",
        "objective.launch_feature": "Launch a feature",
        "objective.educate_users": "Educate users",
        "objective.other": "Marketing objective",
        "kpi.tracked_clicks": "Tracked clicks",
        "kpi.published_posts": "Published posts",
        "kpi.manual": "Manual KPI",
        "label.Product summary": "Product summary",
        "label.Value proposition": "Value proposition",
        "label.Key features": "Key features",
        "label.Category": "Category",
        "label.Pricing": "Pricing",
        "label.Differentiators": "Differentiators",
        "label.Competitor": "Competitor",
        "label.Description": "Description",
        "label.Target market": "Target market",
        "plan_title": "Week {number}",
    },
    Language.UZ: {
        "no_baseline": "Hozirgi natijalar hali oʻlchanmaydi, shuning uchun boshlangʻich "
        "koʻrsatkich nomaʼlum.",
        "target_note": "«{name}» boʻyicha {target} maqsadi rejadagi moʻljal boʻlib, kafolatlangan "
        "natija emas.",
        "illustrative": "«{name}» boʻyicha {target} maqsadi Mavioning taxminiy farazi.",
        "social_proof": "Ijtimoiy isbot postlarida faqat Product Intelligence boʻlimida "
        "tasdiqlangan mijoz fikrlari yoki keyslardan foydalanish mumkin.",
        "image_illustration": "Bu rasm — sunʼiy intellekt chizgan illyustratsiya, haqiqiy "
        "narsaning surati emas.",
        "image_needs_photo": "Buning uchun haqiqiy surat kerak, shuning uchun hech narsa "
        "chizilmadi. Oʻzingiz olgan suratni yuklang.",
        "image_words": "Rasmdagi yozuvni oʻqib chiqing: u post matni kabi tekshirilmaydi.",
        "left_out": "Tasdiqlangan maʼlumotlarga tayanmaydigan gaplar olib tashlandi.",
        "unconfirmed": "Product Intelligence boʻlimida tasdiqlanmagani uchun faqat faraz "
        "sifatida olindi: {labels}.",
        "limitations_unconfirmed": "Hali hech kim tasdiqlamagan cheklovlar ham hisobga olindi. "
        "Ularni Product Intelligence boʻlimida koʻrib chiqing.",
        "request_figures": "Soʻrovingizdagi bu raqamlarni hech narsa tasdiqlamaydi, shuning uchun "
        "ishlatilmadi: {figures}. Raqam toʻgʻri va kerak boʻlsa, uni fakt sifatida qoʻshib "
        "tasdiqlang.",
        "not_supported": "Tasdiqlangan maʼlumotlar buni qoʻllamaydi.",
        "not_done": "Bajarilmadi: {asked} — {why}",
        "check_limitation": "«{limitation}» cheklovi bilan solishtirib koʻring: «{sentence}»",
        "objective.grow_signups": "Roʻyxatdan oʻtishlarni koʻpaytirish",
        "objective.community_awareness": "Hamjamiyatda tanilishni oshirish",
        "objective.launch_feature": "Yangi funksiyani ishga tushirish",
        "objective.educate_users": "Foydalanuvchilarni oʻrgatish",
        "objective.other": "Marketing maqsadi",
        "kpi.tracked_clicks": "Kuzatilgan bosishlar",
        "kpi.published_posts": "Eʼlon qilingan postlar",
        "kpi.manual": "Qoʻlda kiritiladigan koʻrsatkich",
        "label.Product summary": "Mahsulot tavsifi",
        "label.Value proposition": "Qiymat taklifi",
        "label.Key features": "Asosiy imkoniyatlar",
        "label.Category": "Toifa",
        "label.Pricing": "Narxlar",
        "label.Differentiators": "Ajralib turadigan jihatlar",
        "label.Competitor": "Raqobatchi",
        "label.Description": "Tavsif",
        "label.Target market": "Maqsadli bozor",
        "plan_title": "{number}-hafta",
    },
    Language.RU: {
        "no_baseline": "Текущие результаты пока не измеряются, поэтому исходный уровень "
        "неизвестен.",
        "target_note": "Цель {target} по показателю «{name}» — это плановый ориентир, а не "
        "гарантированный результат.",
        "illustrative": "Цель {target} по показателю «{name}» — примерное предположение Mavio.",
        "social_proof": "В постах с социальными доказательствами можно использовать только отзывы "
        "клиентов и кейсы, подтверждённые в Product Intelligence.",
        "image_illustration": "Это иллюстрация, нарисованная ИИ, а не фотография настоящего "
        "объекта.",
        "image_needs_photo": "Здесь нужно настоящее фото, поэтому ничего не нарисовано. "
        "Загрузите свою фотографию.",
        "image_words": "Прочитайте надпись на картинке: она не проверяется, как текст поста.",
        "left_out": "Утверждения, не подкреплённые подтверждёнными данными, удалены.",
        "unconfirmed": "Не подтверждено в Product Intelligence, поэтому принято только как "
        "предположение: {labels}.",
        "limitations_unconfirmed": "Учтены и ограничения, которые ещё никто не подтвердил. "
        "Проверьте их в Product Intelligence.",
        "request_figures": "Эти цифры из вашего запроса ничем не подтверждены, поэтому не "
        "использованы: {figures}. Если цифра верна и нужна, добавьте её как факт и "
        "подтвердите.",
        "not_supported": "Подтверждённые данные этого не поддерживают.",
        "not_done": "Не сделано: {asked} — {why}",
        "check_limitation": "Сверьте с ограничением «{limitation}»: «{sentence}»",
        "objective.grow_signups": "Увеличить число регистраций",
        "objective.community_awareness": "Повысить узнаваемость в сообществе",
        "objective.launch_feature": "Запустить новую функцию",
        "objective.educate_users": "Обучить пользователей",
        "objective.other": "Маркетинговая цель",
        "kpi.tracked_clicks": "Отслеживаемые клики",
        "kpi.published_posts": "Опубликованные посты",
        "kpi.manual": "Показатель, вносимый вручную",
        "label.Product summary": "Описание продукта",
        "label.Value proposition": "Ценностное предложение",
        "label.Key features": "Ключевые возможности",
        "label.Category": "Категория",
        "label.Pricing": "Цены",
        "label.Differentiators": "Отличия",
        "label.Competitor": "Конкурент",
        "label.Description": "Описание",
        "label.Target market": "Целевой рынок",
        "plan_title": "Неделя {number}",
    },
}


def text(language, key, **values) -> str:
    return _TEXTS[Language(language)][key].format(**values)


def objective(language, value) -> str:
    return text(language, f"objective.{value}")


def kpi(language, value) -> str:
    return text(language, f"kpi.{value}")


def label(language, name) -> str:
    """Of a detail of the product; one that a person named stays as they wrote it."""
    return _TEXTS[Language(language)].get(f"label.{name}", name)
