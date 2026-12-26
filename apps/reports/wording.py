"""The words of an exported report, in the reader's language. A code without a wording is
written in its English form, which is the code itself."""

# code or heading: (English, Uzbek, Russian)
WORDS = {
    # headings
    "product": ("Product", "Mahsulot", "Продукт"),
    "week": ("Week", "Hafta", "Неделя"),
    "time_zone": ("Time zone", "Vaqt mintaqasi", "Часовой пояс"),
    "made": ("Made", "Tayyorlangan", "Составлен"),
    "metric": ("Metric", "Koʻrsatkich", "Показатель"),
    "value": ("Value", "Qiymat", "Значение"),
    "status": ("Status", "Holat", "Статус"),
    "source": ("Source", "Manba", "Источник"),
    "note": ("Note", "Izoh", "Примечание"),
    "previous_week": ("Previous week", "Oldingi hafta", "Прошлая неделя"),
    "change": ("Change, %", "Oʻzgarish, %", "Изменение, %"),
    "goal": ("Goal", "Maqsad", "Цель"),
    "target": ("Target", "Moʻljal", "План"),
    "pace": ("Pace", "Surʼat", "Темп"),
    "post": ("Post", "Post", "Пост"),
    "title": ("Title", "Sarlavha", "Заголовок"),
    "published": ("Published", "Eʼlon qilingan", "Опубликован"),
    "confirmed_by": ("Confirmed by", "Kim tasdiqlagan", "Кем подтверждён"),
    "clicks": ("Clicks", "Bosishlar", "Переходы"),
    "attention": ("Needs attention", "Eʼtibor talab qiladi", "Требует внимания"),
    "item": ("Item", "Nima", "Что"),
    "since": ("Since", "Qachondan", "С какого времени"),
    "reason": ("Reason", "Sabab", "Причина"),
    # metric names
    "tracked_clicks": (
        "Tracked link clicks",
        "Kuzatiladigan havola bosishlari",
        "Переходы по отслеживаемым ссылкам",
    ),
    "published_posts": ("Published posts", "Eʼlon qilingan postlar", "Опубликованные посты"),
    "published_by_person": (
        "Published, as a person says",
        "Eʼlon qilingan (inson belgilagan)",
        "Опубликовано со слов человека",
    ),
    "planned_tasks": ("Planned tasks", "Rejalashtirilgan vazifalar", "Запланированные задачи"),
    "completed_tasks": ("Completed tasks", "Bajarilgan vazifalar", "Выполненные задачи"),
    "completion_rate": ("Completion rate", "Bajarilish ulushi", "Доля выполнения"),
    "publishing_success_rate": (
        "Publishing success rate",
        "Muvaffaqiyatli joylash ulushi",
        "Доля успешных публикаций",
    ),
    "approval_wait_hours": (
        "Average wait for approval",
        "Tasdiqni oʻrtacha kutish",
        "Среднее ожидание одобрения",
    ),
    "views": ("Views", "Koʻrishlar", "Просмотры"),
    "reactions": ("Reactions", "Reaksiyalar", "Реакции"),
    "sign_ups": ("Sign-ups", "Roʻyxatdan oʻtishlar", "Регистрации"),
    # states and sources
    "measured": ("measured", "oʻlchangan", "измерено"),
    "manual": ("entered by a person", "inson kiritgan", "внесено человеком"),
    "unavailable": ("unavailable", "maʼlumot yoʻq", "нет данных"),
    "not_configured": ("not configured", "sozlanmagan", "не настроено"),
    "comparison_unavailable": (
        "comparison unavailable",
        "taqqoslab boʻlmaydi",
        "сравнение недоступно",
    ),
    "mavio_publishing_log": (
        "Mavio publishing log",
        "Mavio joylash jurnali",
        "Журнал публикаций Mavio",
    ),
    "mavio_task_log": ("Mavio task log", "Mavio vazifalar jurnali", "Журнал задач Mavio"),
    "mavio_link_tracker": (
        "Mavio link tracker",
        "Mavio havola hisoblagichi",
        "Счётчик ссылок Mavio",
    ),
    "mavio_audit_log": ("Mavio activity log", "Mavio amallar jurnali", "Журнал действий Mavio"),
    "entered_by_a_person": ("entered by a person", "inson kiritgan", "внесено человеком"),
    # why something is unknown or partial
    "no_published_link": (
        "no published post has a tracked link",
        "eʼlon qilingan postlarda kuzatiladigan havola yoʻq",
        "ни в одном посте нет отслеживаемой ссылки",
    ),
    "no_tracked_link": ("no tracked link", "kuzatiladigan havola yoʻq", "нет отслеживаемой ссылки"),
    "before_tracking": (
        "before clicks were tracked",
        "bosishlar hisoblanishidan oldin",
        "до начала подсчёта переходов",
    ),
    "partly_before_tracking": (
        "partly before clicks were tracked",
        "qisman hisob boshlanishidan oldin",
        "частично до начала подсчёта",
    ),
    "before_product": (
        "before the product was added",
        "mahsulot qoʻshilishidan oldin",
        "до добавления продукта",
    ),
    "partly_before_product": (
        "partly before the product was added",
        "qisman mahsulot qoʻshilishidan oldin",
        "частично до добавления продукта",
    ),
    "no_entries": ("nothing was entered", "qiymat kiritilmagan", "значения не внесены"),
    "not_started": ("not started yet", "hali boshlanmagan", "ещё не началось"),
    "not_supported": ("not measured", "oʻlchanmaydi", "не измеряется"),
    "no_approvals_after_review": (
        "no approvals after review",
        "koʻrikdan keyin tasdiqlanganlar yoʻq",
        "нет одобрений после проверки",
    ),
    # pace
    "not_available": ("not available", "maʼlumot yoʻq", "нет данных"),
    "achieved": ("achieved", "erishildi", "достигнуто"),
    "no_deadline": ("no deadline", "muddatsiz", "без срока"),
    "on_track": ("on track", "rejada ketyapti", "по плану"),
    "behind": ("behind", "ortda qolyapti", "отставание"),
    "ahead": ("ahead", "rejadan oldinda", "с опережением"),
    # goals
    "grow_signups": ("Grow sign-ups", "Roʻyxatdan oʻtishni koʻpaytirish", "Рост регистраций"),
    "community_awareness": (
        "Community awareness",
        "Auditoriyada tanilish",
        "Узнаваемость в сообществе",
    ),
    "launch_feature": ("Launch a feature", "Yangi imkoniyatni ishga tushirish", "Запуск функции"),
    "educate_users": ("Educate users", "Foydalanuvchilarni oʻrgatish", "Обучение пользователей"),
    "other": ("Other", "Boshqa", "Другое"),
    # posts and what needs attention
    "telegram": ("Telegram", "Telegram", "Telegram"),
    "person": ("a person", "inson", "человек"),
    "task_blocked": ("Blocked task", "Toʻxtab qolgan vazifa", "Заблокированная задача"),
    "task_failed": ("Failed task", "Bajarilmagan vazifa", "Невыполненная задача"),
    "task_late": ("Late task", "Kechikkan vazifa", "Просроченная задача"),
    "publication_problem": ("Sending problem", "Joylashda muammo", "Проблема с публикацией"),
    "approval_waiting": ("Waiting for approval", "Tasdiq kutyapti", "Ждёт одобрения"),
    "planned": ("planned", "rejalashtirilgan", "запланирована"),
    "scheduled": ("scheduled", "vaqti belgilangan", "назначена на время"),
    "in_progress": ("in progress", "bajarilyapti", "в работе"),
    "waiting_for_approval": ("waiting for approval", "tasdiq kutyapti", "ждёт одобрения"),
    "blocked": ("blocked", "toʻxtab qolgan", "заблокировано"),
    "failed": ("failed", "amalga oshmadi", "не удалось"),
    "uncertain": ("uncertain", "natijasi nomaʼlum", "результат неизвестен"),
    "waits_for": ("waits for", "kutmoqda:", "ждёт"),
}
_COLUMN = {"en-US": 0, "uz": 1, "ru": 2}


def word(code, language) -> str:
    if code is None:
        return ""
    words = WORDS.get(code)
    return words[_COLUMN.get(language, 0)] if words else code
