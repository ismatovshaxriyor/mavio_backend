# Mavio backend: tahlil va to'liq reja

## Context

Stitch'da «Mavio AI Marketing Workspace» dizayni tayyor: 208 ta ekran va dizayn tizimi. Backend hali yo'q, `mavio_backend/` papkasi bo'sh. Maqsad: ekranlardagi barcha oqimlarni ta'minlaydigan backend va frontend jamoasi uchun API hujjati.

**Mavio nima:** startap va kichik jamoalar uchun AI marketing xodimi. U mahsulotni o'rganadi, strategiya va haftalik reja tuzadi, Telegram postlar yozadi, inson tasdig'idan keyin e'lon qiladi va natijani o'lchaydi.

**Tanlangan stack:** Django + DRF + Celery, PostgreSQL, Redis. AI: Claude, OpenAI, Gemini va OpenAI bilan mos istalgan xizmat, kaliti admin orqali ulanadi.

Manba: `~/Downloads/stitch_mavio_ai_marketing_workspace.zip` (ekranlar matni o'qildi; dark mode takrorlari alohida ko'rilmadi).

---

## 1. UI tahlili

### Asosiy oqim

`Workspace → Product → Onboarding (7 qadam) → Product Intelligence → Strategy → Weekly plan → Task → Content → Approval → Telegram → Click tracking → Report → Recommendation → keyingi reja`

| Ekranlar | Modul | Backend uchun muhim talab |
|---|---|---|
| 01–13 | Overview, mahsulotlar | Jamlangan dashboard, arxivlash va tiklash |
| 14–24 | Onboarding | Qoralama saqlanadi, sayt tahlili fonda ishlaydi, qisman natija bo'lishi mumkin |
| 25–34 | Product Intelligence | Har bir faktning manbasi bor; tasdiqlangan fakt avtomatik o'zgarmaydi, konflikt ko'rsatiladi |
| 35–53 | Strategiya, haftalik reja | Versiyalar, taqqoslash, tasdiqlash; yangi versiya faqat kelgusi rejalarga ta'sir qiladi |
| 54–71 | Ask Mavio | Mahsulotga ajratilgan chat, manbalar, taklif kartalari (chat o'zi hech narsa e'lon qilmaydi) |
| 72–91 | Tasks, Calendar | Bog'liqliklar, 8 holat, qayta rejalashtirish, bekor qilish doirasi |
| 92–119 | Content Studio | Versiyalar, sifat tekshiruvi, aniq versiyani tasdiqlash, noaniq e'lon natijasi |
| 120–146 | Telegram, UTM | 7 qadamli ulash, token shifrlangan, sog'liq tekshiruvi, bosishlar hisobi |
| 147–171 | Reports, Goals | Mavjud bo'lmagan metrika `0` emas, `unavailable`; hisobot o'zgarmas snapshot |
| 172–184 | Agent Activity, Controls | Run bosqichlari, pauza, muddati o'tgan ishlarni ko'rib chiqish |
| 185–208 | Workspace, AI usage, auth, audit | 4 rol, byudjet, bildirishnomalar, sessiyalar, o'zgarmas audit |

### Buzilmas qoidalar (serverda majburlanadi, testlanadi)

1. Tashqi e'lon faqat inson tasdiqlagan **aniq versiya** uchun. Agentda tasdiqlash yoki e'lon qilish vositasi umuman yo'q.
2. Mahsulotlar to'liq ajratilgan: bilim, chat, token, agent holati.
3. Natijasi noaniq e'lon hech qachon avtomatik takrorlanmaydi.
4. Pauza paytida yangi run va e'lon boshlanmaydi; davom ettirilganda o'tib ketgan postlar jimgina chiqmaydi.
5. AI tasdiqlangan fakt, faol strategiya yoki tasdiqlangan rejani o'zi o'zgartirmaydi.
6. Byudjet 100% bo'lsa, faqat AI ishlari to'xtaydi; qo'lda tahrir va tasdiqlangan e'lonlar davom etadi.
7. Token, prompt va modelning ichki mulohazasi API, log va auditga chiqmaydi. Soxta progress foizi yo'q.

### Dizayndagi ziddiyatlar va taklif qilingan qaror

| Ziddiyat | Qaror |
|---|---|
| AI limiti uch xil: 500 action (70), 150k token (07), $50 (191–195) | Yagona o'lchov: **USD byudjet**. 07 va 70 ekran matni o'zgaradi |
| Vaqt o'zgarsa qayta tasdiq kerakmi: 84 va 108 «ha», 88 «boshqa haftaga o'tsa» | **Har qanday vaqt o'zgarishi** qayta tasdiq talab qiladi; tasdiqlash huquqi bor odam buni shu so'rovning o'zida tasdiqlay oladi |
| Kanal almashganda: 140 postlar ko'chadi, 112 tasdiq bekor bo'ladi | Postlar ko'chadi, lekin `needs_review` holatida |
| Onboarding KPI: views, reactions, obunachilar (20); boshqa joyda «Unavailable in MVP» | API'da faqat click, post soni va qo'lda kiritiladigan KPI |
| 114-ekranda «Attributed signups: 9» | Qaytarilmaydi, `unavailable` |
| «Failure: Bell + Email» (132) va «Email MVP'da yo'q» (199) | Email faqat auth va taklifnoma uchun; ogohlantirishlar in-app |
| Rasm biriktirilganda ham 4096 belgi (100) | Telegram'da rasm izohi **1024** belgigacha: rasmli post shu limit bilan tekshiriladi |
| Preview'da oddiy UTM havola, hisob esa `go.mavio.ai/lk/...` orqali | Havola **tasdiqdan oldin** almashtiriladi: inson aynan chiqadigan matnni ko'radi |
| UTC va PST aralash | Bazada UTC; ko'rsatish mahsulot timezone'ida (IANA nomi, DST hisobga olinadi) |

**Dizaynda ekrani yo'q, lekin kerak:** egalikni o'tkazish, email almashtirish, workspace yoki akkauntni o'chirish. Birinchi ikkitasining API'si 1-bosqichga kiradi, o'chirish MVP'dan keyin.

---

## 2. Arxitektura

**Versiyalar** (birga o'rnatilishi `uv` bilan tekshirildi): Python 3.13, Django 6.1, DRF 3.18, Celery 5.7, psycopg 3, `anthropic` 2.x, `openai` 3.x, `google-genai` 3.x. `django-celery-beat` ishlatilmaydi: Django 6.1 bilan u juda eski bog'liqliklarni tortdi. Jadval bazada turadi, Celery beat faqat qisqa «tick» beradi.

**Jarayonlar:** `web` (ASGI, uvicorn), `worker-ai`, `worker-publish`, `worker-default`, `beat`, Postgres, Redis, S3-mos fayl ombori.

```
mavio_backend/
  config/            settings (base/dev/prod/test), urls, asgi, celery
  apps/
    core/            xatolar, UUID/timestamp modellar, tenancy, crypto, safe_http, idempotency
    accounts/        User, sessiya, email tasdiq, parol
    workspaces/      Workspace, Membership, ProductAccess, Invitation
    products/        Product, onboarding, arxiv, o'chirish, overview
    intelligence/    KnowledgeSource, Fact, FactConflict, Audience, Competitor, BrandGuideline
    strategy/        Strategy, StrategyVersion, WeeklyPlan
    tasks/           Task, TaskDependency, kalendar
    content/         Content, ContentVersion, QualityCheck, Approval
    publishing/      Publication, PublicationAttempt
    integrations/    TelegramConnection, IntegrationEvent
    tracking/        TrackingConfig, TrackedLink, ClickEvent, ClickDaily
    agent/           AgentState, AgentRun, RunStage, RunEvent, pipelines/, tools/
    ai/              ProviderCredential, AIModel, ModelRoute, adapters/, router, promptlar
    chat/            Conversation, Message, Proposal
    usage/           Budget, UsageReservation, UsageRecord
    reports/         Goal, KpiEntry, Report, Insight, Recommendation
    notifications/   Notification, NotificationPreference
    audit/           AuditEvent
  tests/  docs/  deploy/
```

**Kod uslubi:** view yupqa, yozuvlar `services.py` da, ko'rish so'rovlari `selectors.py` da. Holat o'zgarishi faqat service funksiyasi orqali.

**Qayta ishlatiladigan kod** (nusxa olib moslashtiriladi):
- `OilaOs-Backend/core/errors.py`: `APIError` va `{"error": {code, message, details}}` formati.
- `YolUp_Backend/apps/core/models.py`: `TimeStampedUUIDModel`; `apps/core/permissions.py`: ruxsatlar registri.
- `Navigo-Crm/apps/tenants/crypto.py`: `MultiFernet` va kalit rotatsiyasi.
- `OilaOs-Backend/pyproject.toml`: uv, ruff, pytest sozlamalari.
- YolUp'dagi `audit.record()` xatoni yutadi va `X-Forwarded-For` ga ishonadi. Mavio'da tasdiq auditi **asosiy tranzaksiya ichida** yoziladi, IP faqat ishonchli proksidan olinadi.

### Muhim texnik yechimlar

**Auth.** Django sessiyasi, `httpOnly` cookie va CSRF. JWT emas: 207-ekran sessiyani darhol bekor qilishni talab qiladi, SSE ham cookie bilan ishlaydi. Parol Argon2, kamida 10 belgi. Login va parol tiklashda rate limit; javob email mavjudligini oshkor qilmaydi.

**Tenancy.** URL'dagi mahsulot `get_product_or_404(user, id)` orqali olinadi, barcha so'rovlar shu obyektdan boshlanadi. Begona obyekt uchun `404`. Barcha endpoint'larni begona foydalanuvchi bilan aylanib chiqadigan umumiy test bo'ladi.

**Rollar.**

| Amal | Owner | Admin | Editor | Viewer |
|---|:-:|:-:|:-:|:-:|
| Ko'rish (ruxsat berilgan mahsulot) | ✓ | ✓ | ✓ | ✓ |
| Kontent, task, Ask Mavio | ✓ | ✓ | ✓ | – |
| Strategiya, reja, e'lonni tasdiqlash | ✓ | ✓ | – | – |
| Telegram, a'zolar, agent pauzasi | ✓ | ✓ | – | – |
| Byudjet, mahsulotni o'chirish, egalik | ✓ | – | – | – |

Oxirgi Owner'ni pasaytirish yoki o'chirish mumkin emas. Byudjet, agent pauzasi va strategiya tasdig'i kimga tegishli ekani dizaynda aniq yozilmagan: jadvaldagi taqsimot mening taklifim.

**Agent run.** `AgentRun` nomli bosqichlardan iborat (`RunStage`: pending, running, completed, failed, skipped). Har bosqich natijasi saqlanadi, retry to'xtagan joydan davom etadi. Bekor qilish va pauza bosqichlar orasida tekshiriladi. `RunEvent` jadvali SSE uchun manba, shuning uchun sahifadan chiqib qaytilsa hech narsa yo'qolmaydi (`Last-Event-ID`).

Pipeline'lar: `analyze_product`, `resync_source`, `generate_strategy`, `revise_strategy_section`, `generate_weekly_plan`, `generate_content`, `revise_content`, `execute_task`, `weekly_report`, `chat_turn`. Tartibni kod boshqaradi; erkin tool-loop faqat `chat_turn` da.

**AI qatlami: istalgan provayder kaliti.** Agent kodi provayderni bilmaydi, faqat alias va umumiy interfeysni ishlatadi: `generate_structured()`, `stream_text()`, `run_tools()`.

| Adapter | Nimani qamraydi |
|---|---|
| `anthropic` | Claude (rasmiy SDK) |
| `openai` | OpenAI (rasmiy SDK) |
| `gemini` | Google Gemini (`google-genai` SDK) |
| `openai_compatible` | `base_url` + kalit bilan ishlaydigan boshqa xizmatlar: DeepSeek, Groq, Mistral, OpenRouter, lokal vLLM/Ollama va h.k. |

Provayder qo'shish uchun kod yozilmaydi, hammasi bazada va Django admin orqali boshqariladi:
- `ProviderCredential`: adapter, nom, `base_url`, shifrlangan kalit (faqat oxirgi 4 belgi ko'rinadi), holat, ixtiyoriy `workspace`.
- `AIModel`: model ID, kirish/chiqish/kesh narxi, kontekst hajmi, imkoniyatlari (structured output, tools, streaming).
- `ModelRoute`: alias → modellar tartibi. Birinchisi asosiy, qolganlari navbatdagi zaxira.

**Kalit qo'shilganda tekshiruv:** ulanish, JSON javob, tool-calling va streaming bo'yicha kichik sinov so'rovlari yuboriladi. Natijaga qarab model faqat o'zi uddalaydigan vazifalarga ulanadi: masalan, tool'siz model hisobot yozadi, lekin Ask Mavio'da ishlamaydi. Structured output bo'lmasa, JSON prompt orqali so'raladi, Pydantic bilan tekshiriladi va bir marta qayta so'raladi.

**Boshlang'ich yo'naltirish** (admin'da istalgan payt o'zgaradi; bitta provayder kaliti bo'lsa ham tizim ishlaydi):

| Alias | Asosiy | Zaxira |
|---|---|---|
| `reasoning-standard` | `claude-opus-5-6` ($4 / $20, 1M token) | OpenAI → Gemini |
| `fast-extract` | `claude-haiku-5-5` ($0.10 / $0.50, 100K tokengacha prompt) | Gemini → OpenAI |

- **Kalit egasi:** MVP'da kalitlarni Mavio administratori kiritadi. Mijoz o'z kalitini ulashi (BYOK) uchun `workspace` maydoni tayyor turadi, lekin dizaynda bunday ekran yo'q, shuning uchun API'si keyinga qoladi.
- Narxi kiritilmagan model ishga tushmaydi, aks holda byudjet hisobi buziladi.
- `base_url` ni faqat administrator kiritadi va u `safe_http` qoidasidan o'tadi; lokal model manzili alohida ruxsat ro'yxatida bo'ladi.
- OpenAI va Gemini model ID va narxlari 3-bosqichda rasmiy sahifadan tasdiqlanadi (OpenAI bo'yicha qidiruvdagi nusxalar bir-biriga zid chiqdi).
- Zaxiraga faqat uzilish, timeout yoki 429 da o'tiladi; noto'g'ri kalit (401) administratorga ogohlantirish beradi. O'tish **bosqich yoki chat navbati boshidan** bo'ladi, tool-loop o'rtasida emas: thinking bloklari modelga bog'langan.
- Model rad etsa (`refusal`), so'rov boshqa kompaniya modeliga yuborilmaydi; Claude Opus'da uning o'z `fallbacks` mexanizmi ishlaydi, Haiku'da bosqich xato bilan tugaydi.
- `claude-opus-5-6` da majburiy `tool_choice` ishlamaydi: JSON uchun structured output, natija baribir Pydantic bilan tekshiriladi.
- `claude-opus-5-6` ma'lumotni 30 kun saqlashni talab qiladi, buni maxfiylik siyosatida yozish kerak.
- Sayt va hujjat matni ishonchsiz ma'lumot sifatida ajratib beriladi. Asosiy himoya prompt emas, vositalar ro'yxatining cheklangani.

**Byudjet.** Har chaqiruvdan oldin workspace qatori qulflanib, eng yuqori ehtimoliy narx band qilinadi (`UsageReservation`), keyin haqiqiy `usage` bilan yopiladi. Workspace va mahsulot limiti birga tekshiriladi. 80%, 90% va 100% da bir martalik bildirishnoma. Pul `Decimal` da.

**E'lon qilish** (eng xavfli qism).
```
scheduled → validating → dispatching → published
                 ↓            ├→ failed      (aniq rad: 400/401/403)
              blocked         ├→ scheduled   (429 yoki ulanish o'rnatilmagan: xavfsiz takror)
                              └→ uncertain   (timeout, 5xx, worker o'chib qolgan)
```
- `PublicationAttempt` HTTP so'rovdan **oldin** commit qilinadi. Bot API'da idempotency kaliti yo'q, shuning uchun `dispatching` da qolib ketgan urinish `uncertain` bo'ladi.
- Bitta kontent versiyasiga bitta faol e'lon: bazada partial unique constraint.
- Yuborishdan oldin qayta tekshiriladi: tasdiq hash'i, kanal, vaqt, agent pauzasi, ulanish holati.
- Tick 15 soniyada bir marta `SELECT … FOR UPDATE SKIP LOCKED` bilan oladi. Belgilangan vaqtdan 15 daqiqadan ortiq kechikkan post avtomatik chiqmaydi, `overdue` bo'ladi.
- Telegram tavsiyasi: bitta chatga sekundiga bittadan ko'p emas, jami 30 atrofida.

**Tasdiq.** `Approval` = versiya + kontent hash + kanal + vaqt + kim. Yozuv o'zgarmas. Versiyalar ham o'zgarmas: tahrir yangi versiya ochadi va jadvalni to'xtatadi.

**Click tracking.** `go.mavio.ai/lk/<slug>`: manzil faqat bazadan olinadi (open redirect yo'q), `302`, yozuv fonda. Telegram preview boti va `HEAD` so'rovlari alohida belgilanadi. Xom IP saqlanmaydi. Hisobotlar `ClickDaily` dan o'qiydi.

**Metrika formati:** `{"value": 264, "status": "measured|manual|unavailable|not_configured", "source": "...", "reason": null}`. Taqqoslash bazasi 0 bo'lsa, foiz o'rniga `comparison_unavailable`.

**Tashqi URL'lar** (`core/safe_http.py`): ichki IP'lar bloklanadi, har redirect qayta tekshiriladi, hajm va vaqt cheklangan, `robots.txt` hurmat qilinadi. 401/403 sahifa taxmin qilinmaydi, xato sifatida ko'rsatiladi.

---

## 3. API (`/api/v1`, OpenAPI: drf-spectacular)

`P` = `/products/{id}`, `W` = `/workspaces/{id}`. Uzoq ishlar `202` va `run_id` qaytaradi. Ro'yxatlar cursor pagination bilan. Xavfli `POST` larda `Idempotency-Key`, tahrirlarda `version` (mos kelmasa `409`).

| Guruh | Asosiy endpoint'lar |
|---|---|
| Auth | `/auth/{register,login,logout,verify-email,resend-verification,forgot-password,reset-password}`, `/me`, `/me/{password,email,sessions}` |
| Workspace | `/workspaces`, `W`, `W/{members,invitations,overview,audit,integration-health,agent-activity,performance}`, `W/transfer-ownership`, `/invitations/{token}/accept` |
| Product | `W/products`, `P`, `P/{overview,archive,restore,onboarding,onboarding/finish}`; `DELETE P` (nomini yozib tasdiqlash) |
| Intelligence | `P/{sources,facts,conflicts,audiences,competitors,brand}`, `…/sources/{id}/resync`, `…/facts/{id}/confirm`, `…/conflicts/{id}/resolve` |
| Strategy | `P/strategies`, `…/generate`, `…/versions/{id}/{approve,reject,revise-section}`, `…/compare`, `P/weekly-plans`, `…/generate`, `…/{id}/{approve,pause}` |
| Tasks | `P/tasks`, `…/{id}/{run,schedule,cancel,retry}`, `P/calendar?from&to` |
| Content | `P/content`, `…/generate`, `…/{id}/{versions,revise,checks,submit,approve,request-changes,schedule,unschedule,restore,duplicate}` |
| Publishing | `P/publications`, `…/{id}/{retry,mark-published,confirm-not-sent}` |
| Telegram | `P/integrations/telegram`, `…/{token,channel,verify,test-post,preferences,disconnect,activity}` |
| Tracking | `P/tracking`, `P/tracking/test`, `P/links` |
| Agent | `P/agent`, `P/agent/{pause,resume,resume-preview,preferences}`, `P/runs`, `/runs/{id}`, `/runs/{id}/{cancel,retry,events}` (SSE) |
| Ask Mavio | `P/conversations`, `…/{id}/messages`, `…/{id}/stop`, `/proposals/{id}/{confirm,dismiss}` |
| Reports | `P/reports/{overview,content,execution}`, `P/weekly-reports`, `…/{id}/export.csv`, `P/goals`, `…/{id}/kpi-entries`, `P/recommendations` |
| Usage | `W/usage`, `W/usage/{products,records}`, `W/budget`, `W/billing` |
| Boshqa | `W/notifications`, `…/read-all`, `…/preferences`, `P/search`, `/healthz`, `/readyz` |

### Frontend uchun hujjat: `api-docs` branch

Frontend jamoasi API'ni faqat shu branch orqali ulaydi. U alohida (orphan) branch: ichida kod, sozlama va ichki reja yo'q.

```
README.md          boshlash: base URL, sessiya va CSRF, xato formati, pagination, Idempotency-Key, SSE
screens.md         ekran raqami -> kerakli endpoint'lar
<modul>.md         har endpoint: ruxsat, so'rov, javob namunasi, xato kodlari, keyingi qadam
openapi.yaml       tip va klient generatsiyasi uchun
CHANGELOG.md       har o'zgarish; frontend'ni buzadigani alohida belgilanadi
```

- Manba `main` dagi `docs/api/`: hujjat kod bilan birga yoziladi. Branch qo'lda tahrirlanmaydi, `scripts/publish_api_docs.sh` uni shu papkadan yig'adi.
- `docs/PLAN.md` va `docs/design/` branch'ga chiqmaydi.
- Har bosqich tekshiruvdan o'tgach yangilanadi. CI `openapi.yaml` eskirgan bo'lsa xato beradi.

---

## 4. Bosqichlar

Har bosqich o'z testlari, migratsiyasi va API hujjati bilan tugaydi.

| # | Bosqich | Tarkibi | Tayyor mezoni |
|---|---|---|---|
| 0 | Poydevor | Ikki agent fayli, loyiha skeleti, sozlamalar, docker-compose, CI, xato formati, crypto, `docs/` (shu tahlil va ekran → endpoint jadvali) | `docker compose up`, health va CI buyruqlari yashil |
| 1 | Auth va workspace | Akkaunt, sessiyalar, rollar, taklifnoma, audit, bildirishnoma asosi | 185–190 va 197–208 ekranlar; rol va tenancy testlari |
| 2 | Product va Intelligence | Mahsulot CRUD, onboarding, manbalar, faktlar, konfliktlar, `safe_http` | Qo'lda onboarding to'liq o'tadi; SSRF testlari |
| 3 | Agent va AI | Run mexanizmi, SSE, 4 ta adapter, kalit tekshiruvi, yo'naltirish, byudjet, sayt tahlili | Haqiqiy sayt tahlil qilinadi; admin'da provayder almashtirilsa, kod o'zgarmasdan ishlaydi; retry bosqichdan davom etadi; parallel so'rovda byudjet oshmaydi |
| 4 | Strategiya, reja, task | Versiyalar, tasdiqlar, bog'liqliklar, kalendar | Strategiya → Week 01 → tasklar oqimi |
| 4c | Bilim xavfsizligi | «Cheklovlar» fakti (dizaynda yo'q), zid manbalar haqida ogohlantirish, foydalanuvchi buyrug'idagi tasdiqlanmagan raqamlarni belgilash | QandNazorat sinovidagi cheklovlar saqlanadi va strategiyaga yetib boradi; eski va yangi narx zidligi ko'rinadi |
| 5a | Kontent | Postlar, o'zgarmas versiyalar, Telegram matni va rasm, sifat tekshiruvi, AI yozishi va tahriri, odamcha yozilgan matnlar | AI faqat qoralama yozadi; tahrir yangi versiya ochadi; bazaning o'zi versiyani o'zgartirtirmaydi |
| 5b | Tasdiq | Ko'rib chiqish, tasdiqlash, jadval, vazifalarga bog'lash | Tahrir tasdiqni bekor qiladi; Editor tasdiqlay olmaydi; ogohlantirishlar ko'rilmaguncha tasdiq yo'q |
| 6a | Telegram | Kanalni ulash, jadval bo'yicha e'lon, `uncertain`, kechikkan postlar, pauza va davom ettirish | Sinov kanaliga post chiqadi; worker o'chirilganda dublikat yo'q |
| 6b | Tracking | Kuzatiladigan havolalar, redirect, bosishlar hisobi, integratsiyalar holati | Havola tasdiqdan oldin almashadi; bosish hisoblanadi, bot va preview alohida |
| 7a | Ask Mavio: suhbat | Chat, kontekst, faqat o'qiydigan vositalar, manbalar, qidiruv | Boshqa mahsulotdan hech narsa o'qilmaydi, suhbat hech narsani o'zgartirmaydi |
| 7b | Ask Mavio: takliflar | Taklif kartalari, tasdiqlash va rad etish | Taklif faqat tasdiqdan keyin yozuv yaratadi, takror bosish dublikat bermaydi |
| 7c | Ziddiyat ogohlantirishi | Post matni yoki vaqti tasdiqlangan faktga zid bo'lsa, so'raydi (vaqt, joy, narx, muddat, shart va h.k.), to'xtatmaydi | Har xil biznes va uch tilda sinov: nechtasi topildi, nechtasi bekorchi |
| 8a | Hisobot va maqsadlar | Metrikalar, bajarilish, maqsadlar, o'zgarmas haftalik hisobot, CSV, hammasi AI'siz | Noma'lum raqam hech qayerda `0` emas; bitta haftaga bitta hisobot, ikki worker bilan ham |
| 8b | Xulosa va tavsiyalar | AI xulosasi, insight, tavsiya, reja o'zgarishi taklifi | Har bir xulosa hisobotdagi raqamga bog'langan; AI ishlamasa ham hisobot to'liq chiqadi |
| 8c | Bosh sahifa va qolgan ekranlar | `W/overview`, `P/overview`, Mavio bajaradigan vazifalar, haftalik reja yakuni | `docs/api/screens.md` da `planned` ekran qolmaydi yoki sababi yozilgan |
| 8d | Avtomatik ishlar | Haftalik reja va post qoralamalarini belgilangan vaqtda tayyorlash (boshida o'chiq) | Bir ish bir marta; pauza va byudjet to'xtatadi |
| 9a | Ishga tushirishga tayyorgarlik | Prod compose, proksi, monitoring, kalit almashtirish, qo'llanma, zaxira va tiklash | Lokal kompyuterda ko'tariladi, zaxiradan tiklanadi |
| 9b | Serverga o'rnatish | Server, domen, SMTP, yuklama tekshiruvi, OpenAPI yakuni | Staging'da to'liq oqim o'tadi |
| 10a | Vazifaga mos model va to'liq xarajat hisobi | Har bir ish turi uchun alohida model; har so'rovda provayder, model, token, narx va vaqt; admin hisoboti | Hisob provayder ma'lumoti bilan solishtiriladi; model kodsiz almashadi |
| 10b | Rasm yaratish | Post uchun rasm (avval Gemini), odam tanlaydi, post bilan birga tasdiqlanadi | Tasdiqsiz rasm chiqmaydi; narxi hisobda ko'rinadi |

Birinchi ko'rsatsa bo'ladigan natija 6-bosqich oxirida: mahsulotdan haqiqiy Telegram postgacha. Tasdiqdan keyin **0-bosqichdan** boshlayman va har bosqich oxirida natijani ko'rsataman.

**MVP'ga kirmaydi** (dizaynda ham shunday): boshqa kanallar, 2FA/SSO, to'lov, PDF eksport, email digest, konversiya tracking'i.

**Keyingi g'oya, jamoa bilan kelishilmagan:** mijozlar bilan suhbat (Telegram'da). Bosqichlari: AI javob tayyorlaydi, odam yuboradi → tasdiqlangan faktlarga o'zi javob beradi → to'liq suhbat. MVP ishga tushgach muhokama qilinadi.

### Ish taqsimoti: 2 agent va yakuniy tekshiruv

Tasdiqdan keyingi birinchi qadam: `mavio_backend/.claude/agents/` da ikkita agent fayli yaratiladi.

| Kim | Model | Vazifasi | Vositalari |
|---|---|---|---|
| `mavio-runner` | Haiku | Fayl qidirish va o'qish, paket o'rnatish (`uv add`), migratsiya, test, lint va boshqa oddiy buyruqlar. Kod yozmaydi, natijani qisqa va xato matni bilan qaytaradi | Read, Grep, Glob, Bash |
| `mavio-coder` | Sonnet | Kod va testlarni to'liq yozish: modellar, service, API, pipeline, hujjat | Read, Write, Edit, Grep, Glob, Bash |
| Asosiy sessiya (men) | Opus | Topshiriqni aniq yozish, natijani tekshirish, bosqichni qabul qilish | – |

**Har bosqich tartibi:**
1. Men bosqichni kichik topshiriqlarga bo'laman: fayllar, talablar, tayyor mezoni.
2. `mavio-runner` kerakli paket va ma'lumotni tayyorlaydi.
3. `mavio-coder` kod va testlarni yozadi.
4. `mavio-runner` to'liq testlar va lint'ni ishga tushiradi.
5. Men yakuniy tekshiruvni qilaman: **diff'ni o'zim o'qiyman va testlarni o'zim qayta yurgizaman**, agent hisobotiga tayanmayman. Tenancy, ruxsatlar, tasdiq, e'lon, byudjet va shifrlash kodini 1-bo'limdagi 7 qoida bo'yicha alohida ko'raman.
6. Kamchilik topilsa, `mavio-coder` ga aniq izoh bilan qaytadi. Toza bo'lgach, natijani sizga ko'rsataman.

**Agentlar uchun chegaralar:** faqat `mavio_backend/` ichida yozadi; `.env` va sirlarni o'qimaydi; commit, push va deploy qilmaydi; yangi paketni faqat topshiriqda aytilgan bo'lsa qo'shadi; testni o'tkazish uchun uni o'chirmaydi yoki bo'shashtirmaydi. Bir vaqtda ikkalasi bitta faylga tegmaydi.

Yangi agent fayllari joriy sessiyada ko'rinmasa, xuddi shu ko'rsatmalar bilan umumiy agent `haiku` va `sonnet` modelida ishga tushiriladi.

---

## 5. Tekshirish

- **Testlar:** pytest haqiqiy PostgreSQL'da (`SKIP LOCKED` SQLite'da tekshirilmaydi). Telegram va AI uchun soxta server; haqiqiy AI chaqiruvi faqat alohida belgilangan testlarda. To'rtala adapter bitta umumiy test to'plamidan o'tadi (JSON, streaming, tools, xatolar, token hisobi).
- **Majburiy ssenariylar:** begona mahsulotga `404`; tasdiqsiz e'lon yo'q; ikki worker bitta postni olmaydi; yuborish paytida uzilish → `uncertain`; 429 → takror; pauza → davom ettirish; parallel byudjet; token logda yo'q; saytdagi prompt injection e'longa olib bormaydi; DST kunida jadval.
- **CI:** `ruff check`, `ruff format --check`, `makemigrations --check`, `check --deploy`, `spectacular --validate --fail-on-warn`, `pytest`.
- **Qo'lda:** 0–6-bosqichlar oqimi Swagger va sinov Telegram kanalida, 208 ekranlik jadval bo'yicha qamrov tekshiruvi.

## 6. Sizdan kerak bo'ladi

- Kamida bitta AI provayder kaliti (3-bosqich; Claude, OpenAI, Gemini yoki boshqasi) va sinov Telegram bot tokeni (6-bosqich). AI kalitini admin panelga, bot tokenini ulash oynasiga o'zingiz kiritasiz, chatga yubormang.
- Tracking uchun domen (dizaynda `go.mavio.ai`), email uchun SMTP va server (9-bosqichgacha).
