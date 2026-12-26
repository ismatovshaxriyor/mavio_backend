"""What Ask Mavio may read of one product, and nothing else.

Every function takes the product from its caller, never from the model, returns plain data and
says which sources it used: `(data, [{type, id, label}])`. Nothing here writes. What is unknown
is absent or says so; it is never 0.
"""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Q

from apps.content import selectors as content
from apps.content import telegram
from apps.content.models import Content
from apps.integrations import selectors as integrations
from apps.intelligence.models import Audience, BrandGuideline, Fact, ReviewStatus
from apps.publishing import selectors as publishing
from apps.reports.goals import reached
from apps.reports.models import Goal
from apps.strategy import selectors as strategy
from apps.strategy.models import StrategyVersion, VersionStatus, WeeklyPlan
from apps.tasks import selectors as tasks
from apps.tasks.models import Task
from apps.tracking import selectors as tracking

LIMIT = 30
_TEXT = 1500  # of one long field


def _source(kind, key, label) -> dict:
    return {"type": kind, "id": str(key) if key else None, "label": label[:120]}


def _cut(value, limit=_TEXT):
    text = "; ".join(map(str, value)) if isinstance(value, list) else str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _listed(rows) -> dict:
    rows = list(rows[: LIMIT + 1])
    return {"items": rows[:LIMIT], "more_not_listed": len(rows) > LIMIT}


def _when(value, product):
    return value.astimezone(ZoneInfo(product.timezone)).isoformat() if value else None


def profile(product):
    facts = list(Fact.objects.filter(product=product).order_by("created_at", "pk")[:80])
    brand = BrandGuideline.objects.filter(product=product).first()
    data = {
        "name": product.name,
        "category": product.category or None,
        "description": _cut(product.description) or None,
        "website": product.website_url or None,
        "target_market": product.target_market or None,
        "confirmed_facts": [
            {"about": f.label, "value": _cut(f.value)}
            for f in facts
            if f.status == ReviewStatus.CONFIRMED
        ],
        "not_yet_confirmed": [
            {"about": f.label, "value": _cut(f.value)}
            for f in facts
            if f.status != ReviewStatus.CONFIRMED
        ],
        "audiences": [
            {"name": a.name, "pain_points": a.pain_points, "wants": a.desired_outcomes}
            for a in Audience.objects.filter(product=product).order_by("created_at")[:5]
        ],
        "brand": {
            "tone": brand.tone or None,
            "preferred_words": brand.preferred_terms,
            "avoided_words": brand.avoided_terms,
        }
        if brand
        else None,
    }
    return data, [_source("product_knowledge", None, "Product knowledge")] if facts else []


def current_strategy(product):
    version = strategy.active_version(product)
    if version is None:
        return {"active_strategy": None}, []
    label = f"Strategy v{version.major}.{version.minor}"
    data = {"version": label, "content": _cut(version.content, 6000)}
    return {"active_strategy": data}, [_source("strategy_version", version.pk, label)]


def _plan(plan, product):
    label = f"Week {plan.week_number} plan ({plan.week_start})"
    return {
        "week": label,
        "status": plan.status,
        "content": _cut(plan.content, 4000),
    }, _source("weekly_plan", plan.pk, label)


def weekly_plans(product):
    found = list(strategy.plans(product)[:3])
    shown = [_plan(plan, product) for plan in found]
    return {"plans": [data for data, _ in shown]}, [source for _, source in shown]


def _task(task, product):
    return {
        "number": f"TSK-{task.number}",
        "title": task.title,
        "type": task.type,
        "status": task.status,
        "priority": task.priority,
        "scheduled_at": _when(task.scheduled_at, product),
        "deadline_at": _when(task.deadline_at, product),
    }


def task_list(product, status=None):
    found = tasks.tasks(product)
    if status:
        found = found.filter(status=status)
    data = _listed(found.order_by("-number"))
    data["items"] = [_task(task, product) for task in data["items"]]
    return data, [_source("tasks", None, "Tasks")] if data["items"] else []


def calendar(product, days_back=7, days_ahead=21):
    today = tracking.today(product)
    first, last = today - timedelta(days=days_back), today + timedelta(days=days_ahead)
    zone = ZoneInfo(product.timezone)
    in_span = Q(scheduled_at__date__gte=first, scheduled_at__date__lte=last)
    found = Task.objects.filter(in_span, product=product).order_by("scheduled_at")[:LIMIT]
    posts = (
        Content.objects.filter(
            product=product,
            approval__scheduled_at__date__gte=first,
            approval__scheduled_at__date__lte=last,
        )
        .select_related("approval__version")
        .order_by("approval__scheduled_at")[:LIMIT]
    )
    data = {
        "today": today.isoformat(),
        "time_zone": str(zone),
        "from": first.isoformat(),
        "to": last.isoformat(),
        "tasks": [_task(task, product) for task in found],
        "posts": [
            {
                "number": f"CNT-{post.number}",
                "title": post.approval.version.title,
                "scheduled_at": _when(post.approval.scheduled_at, product),
            }
            for post in posts
        ],
    }
    used = data["tasks"] or data["posts"]
    return data, [_source("calendar", None, "Calendar")] if used else []


def post_list(product, status=None):
    found = content.contents(product, status=status).order_by("-number")
    data = _listed(found)
    data["items"] = [
        {"number": f"CNT-{p.number}", "title": p.title, "status": p.status} for p in data["items"]
    ]
    return data, [_source("posts", None, "Posts")] if data["items"] else []


def post(product, number: int):
    found = content.contents(product).filter(number=number).first()
    if found is None:
        return {"error": "There is no post with this number."}, []
    version = found.versions.get(number=found.current_version)
    data = {
        "number": f"CNT-{found.number}",
        "title": version.title,
        "status": found.status,
        "text": _cut(telegram.read(version.body).text, 4200),
        "has_picture": version.image_id is not None,
        "scheduled_at": _when(found.approval.scheduled_at, product) if found.approval else None,
    }
    return data, [_source("content", found.pk, f"CNT-{found.number} {version.title}")]


def publication_list(product, status=None):
    found = publishing.publications(product, status=status).order_by("-scheduled_at")
    data = _listed(found)
    data["items"] = [
        {
            "post": f"CNT-{p.content.number}",
            "title": p.version.title,
            "status": p.status,
            "scheduled_at": _when(p.scheduled_at, product),
            "published_at": _when(p.published_at, product),
            "clicks": tracking.publication_clicks(p),
        }
        for p in data["items"][:15]
    ]
    return data, [_source("publications", None, "Publications")] if data["items"] else []


PERIODS = {"last_7_days": 7, "last_30_days": 30, "all_time": None}


def clicks(product, period="last_7_days"):
    days = PERIODS[period]
    since = tracking.today(product) - timedelta(days=days - 1) if days else None
    data = {
        "period": period,
        "since": since.isoformat() if since else None,
        "tracked_link_clicks": tracking.product_clicks(product, since),
        "not_measured_at_all": ["post views", "reactions", "subscribers", "sign-ups", "sales"],
    }
    measured = data["tracked_link_clicks"]["status"] == "measured"
    return data, [_source("clicks", None, "Tracked link clicks")] if measured else []


def goals(product):
    found = list(Goal.objects.filter(product=product).order_by("-is_primary", "created_at")[:10])
    data = [
        {
            "objective": g.objective_text or g.get_objective_display(),
            "kpi": g.kpi_label or g.kpi,
            "target": g.target,
            "cadence": g.cadence,
            "timeframe": g.timeframe,
            "primary": g.is_primary,
            "reached": reached(g),
        }
        for g in found
    ]
    sources = [_source("goal", g.pk, f"Goal: {g.kpi_label or g.kpi}") for g in found]
    return {"goals": data}, sources


def missing(product) -> list[str]:
    """What is not set up yet, by code, so that an answer can say what to add."""
    absent = []
    if not Fact.objects.filter(product=product, status=ReviewStatus.CONFIRMED).exists():
        absent.append("confirmed_knowledge")
    if not Goal.objects.filter(product=product).exists():
        absent.append("marketing_goal")
    if not StrategyVersion.objects.filter(product=product, status=VersionStatus.ACTIVE).exists():
        absent.append("active_strategy")
    if not integrations.can_schedule(product):
        absent.append("telegram_channel")
    return absent


# What a person may attach to a message, each found within the product only.
REFERENCES = ("strategy_version", "weekly_plan", "task", "content", "goal", "fact")


def reference(product, kind: str, key):
    """(data, source) of one attached item; None if the product has no such thing."""
    if kind == "strategy_version":
        found = StrategyVersion.objects.filter(product=product, pk=key).first()
        if found:
            label = f"Strategy v{found.major}.{found.minor}"
            data = {"version": label, "status": found.status, "content": _cut(found.content, 6000)}
            return data, _source(kind, found.pk, label)
    elif kind == "weekly_plan":
        found = WeeklyPlan.objects.filter(product=product, pk=key).first()
        if found:
            return _plan(found, product)
    elif kind == "task":
        found = Task.objects.filter(product=product, pk=key).first()
        if found:
            data = {**_task(found, product), "description": found.description}
            return data, _source(kind, found.pk, f"TSK-{found.number} {found.title}")
    elif kind == "content":
        found = Content.objects.filter(product=product, pk=key).first()
        if found:
            data, sources = post(product, found.number)
            return data, sources[0]
    elif kind == "goal":
        found = Goal.objects.filter(product=product, pk=key).first()
        if found:
            data = {"kpi": found.kpi_label or found.kpi, "target": found.target}
            data["reached"] = reached(found)
            return data, _source(kind, found.pk, f"Goal: {found.kpi_label or found.kpi}")
    elif kind == "fact":
        found = Fact.objects.filter(product=product, pk=key).first()
        if found:
            data = {"about": found.label, "value": _cut(found.value), "status": found.status}
            return data, _source(kind, found.pk, found.label)
    return None
