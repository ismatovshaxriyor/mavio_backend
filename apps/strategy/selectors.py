"""Read queries: versions, readiness and what a generation may be told."""

from django.db.models import Count, Q

from apps.agent.models import AgentRun
from apps.integrations import selectors as integrations
from apps.intelligence.models import (
    Audience,
    AudienceKind,
    BrandGuideline,
    Competitor,
    ConflictStatus,
    Fact,
    FactConflict,
    FactKey,
    KnowledgeSource,
    Origin,
    ReviewStatus,
    SourceStatus,
)
from apps.products.selectors import REQUIRED_FACTS
from apps.reports.models import Goal
from apps.strategy import sections
from apps.strategy.models import (
    APPROVED_PLANS,
    GenerationBrief,
    SectionSuggestion,
    StrategyVersion,
    SuggestionStatus,
    VersionStatus,
    WeeklyPlan,
)

GENERATE = "generate_strategy"
GENERATE_PLAN = "generate_weekly_plan"


def goal_of(product, goal_id=None) -> Goal | None:
    goals = Goal.objects.filter(product=product)
    return (goals.filter(pk=goal_id) if goal_id else goals.filter(is_primary=True)).first()


def audience_of(product, audience_id=None) -> Audience | None:
    """A confirmed one: the primary segment unless another is named."""
    audiences = Audience.objects.filter(product=product, status=ReviewStatus.CONFIRMED)
    if audience_id:
        return audiences.filter(pk=audience_id).first()
    return audiences.filter(kind=AudienceKind.PRIMARY).first()


# Not required, but a post can hardly do without them.
BASIC_FACTS = (
    FactKey.PRODUCT_SUMMARY,
    FactKey.VALUE_PROPOSITION,
    FactKey.KEY_FEATURES,
    FactKey.PRICING,
)


def missing_basics(product) -> list[str]:
    """Keys of the basic facts of which none is confirmed. It informs and blocks nothing."""
    confirmed = set(
        Fact.objects.filter(product=product, status=ReviewStatus.CONFIRMED).values_list(
            "key", flat=True
        )
    )
    return [key.value for key in BASIC_FACTS if key not in confirmed]


def readiness(product, *, goal_id=None, audience_id=None) -> dict:
    """Screen 35, from what is stored now."""
    facts = list(Fact.objects.filter(product=product).values_list("key", "status"))
    confirmed = {key for key, status in facts if status == ReviewStatus.CONFIRMED}
    confirmed_count = sum(status == ReviewStatus.CONFIRMED for _, status in facts)
    sources = KnowledgeSource.objects.filter(
        product=product, status__in=(SourceStatus.READY, SourceStatus.PARTIAL)
    ).count()
    goal = goal_of(product, goal_id)
    audience = audience_of(product, audience_id)
    brand = BrandGuideline.objects.filter(product=product).first()
    channel = integrations.can_schedule(product)
    items = [
        {
            "key": "product_knowledge",
            "required": True,
            "status": "ready" if confirmed >= set(REQUIRED_FACTS) else "missing",
            "detail": {
                "confirmed_facts": confirmed_count,
                "unconfirmed_facts": len(facts) - confirmed_count,
                "sources": sources,
                "missing_facts": [key.value for key in REQUIRED_FACTS if key not in confirmed],
            },
        },
        {
            "key": "target_audience",
            "required": True,
            "status": "ready" if audience else "missing",
            "detail": {"audience_id": str(audience.pk), "name": audience.name}
            if audience
            else None,
        },
        {
            "key": "marketing_goal",
            "required": True,
            "status": "ready" if goal else "missing",
            "detail": {"goal_id": str(goal.pk)} if goal else None,
        },
        {
            "key": "brand_preferences",
            "required": False,
            "status": "ready" if brand and brand.tone else "missing",
            "detail": {"tone": brand.tone} if brand and brand.tone else None,
        },
        # A strategy does not need a channel.
        {
            "key": "telegram_channel",
            "required": False,
            "status": "ready" if channel else "missing",
            "detail": None,
        },
    ]
    ready = all(item["status"] == "ready" for item in items if item["required"])
    return {"ready": ready, "items": items, "missing_basics": missing_basics(product)}


def _fact_text(fact) -> str:
    return "; ".join(fact.value) if isinstance(fact.value, list) else str(fact.value)


def _limitations(product, facts) -> tuple[list[str], list[str]]:
    """(confirmed, not confirmed). What waits in a conflict counts as not confirmed: a caution
    is respected before anyone has looked at it."""
    fact = next((fact for fact in facts if fact.key == FactKey.LIMITATIONS), None)
    if fact is None:
        return [], []
    confirmed = fact.value if fact.status == ReviewStatus.CONFIRMED else []
    waiting = [] if confirmed else list(fact.value)
    for conflict in FactConflict.objects.filter(
        product=product, fact=fact, status=ConflictStatus.OPEN
    ):
        waiting += [item for item in conflict.detected_value if item not in confirmed + waiting]
    return list(confirmed), waiting


def knowledge(product, *, audience_id=None) -> dict:
    """What a model may be told about the product, split by whether a person has confirmed it."""
    every = list(Fact.objects.filter(product=product).order_by("created_at", "pk"))
    facts = [fact for fact in every if fact.key != FactKey.LIMITATIONS]
    cautions, unconfirmed_cautions = _limitations(product, every)
    confirmed, unconfirmed = [], []
    for fact in facts:
        target = confirmed if fact.status == ReviewStatus.CONFIRMED else unconfirmed
        target.append((fact.label, _fact_text(fact)))
    profile = [("Category", product.category), ("Description", product.description)]
    profile.append(("Target market", product.target_market))
    confirmed += [(label, value) for label, value in profile if value]
    audience = audience_of(product, audience_id)
    for competitor in Competitor.objects.filter(product=product).order_by("created_at", "pk"):
        # One found by the analysis has not been looked at by a person.
        target = confirmed if competitor.origin == Origin.USER else unconfirmed
        target.append(("Competitor", competitor.name))
    brand = BrandGuideline.objects.filter(product=product).first()
    return {
        "confirmed": confirmed,
        "unconfirmed": unconfirmed,
        "audience": audience,
        "brand": brand,
        "limitations": cautions,
        "unconfirmed_limitations": unconfirmed_cautions,
    }


# Versions


def versions(product, *, status=None):
    queryset = (
        StrategyVersion.objects.filter(product=product)
        .select_related("based_on")
        .annotate(linked_plans=Count("plans", filter=Q(plans__status__in=APPROVED_PLANS)))
        .order_by(*StrategyVersion._meta.ordering)
    )
    return queryset.filter(status=status) if status else queryset


def active_version(product) -> StrategyVersion | None:
    return versions(product, status=VersionStatus.ACTIVE).first()


def plans(product, *, status=None):
    """With the counts of their tasks."""
    live = ~Q(tasks__status="cancelled")
    queryset = (
        WeeklyPlan.objects.filter(product=product)
        .select_related("strategy_version")
        .annotate(
            tasks_total=Count("tasks", filter=live),
            tasks_completed=Count("tasks", filter=Q(tasks__status="completed")),
        )
        .order_by("-week_start", "-number")
    )
    return queryset.filter(status=status) if status else queryset


def open_suggestions(version):
    """Those a person can still accept or discard, newest first: none once it is not a draft."""
    if version.status != VersionStatus.DRAFT:
        return SectionSuggestion.objects.none()
    return SectionSuggestion.objects.filter(
        version=version, status__in=(SuggestionStatus.PENDING, SuggestionStatus.READY)
    ).order_by("-created_at")


def generation(product) -> dict | None:
    """The latest generation and the draft it writes (screens 37 and 38)."""
    run = (
        AgentRun.objects.filter(product=product, operation=GENERATE)
        .order_by("-number")
        .values("pk", "status")
        .first()
    )
    if run is None:
        return None
    brief = GenerationBrief.objects.filter(run_id=run["pk"]).values("version_id").first()
    version_id = brief["version_id"] if brief else None
    return {"run_id": run["pk"], "status": run["status"], "version_id": version_id}


def current(product) -> dict:
    """Screens 35 and 42."""
    return {
        "active": versions(product, status=VersionStatus.ACTIVE).first(),
        "draft": versions(product, status=VersionStatus.DRAFT).order_by("-updated_at").first(),
        "generation": generation(product),
    }


IMPACT = (
    "Activating {number} only applies to weekly plans made after it. Nothing that was already "
    "approved or scheduled is changed."
)
KEPT = " {count} approved weekly plan(s) made from {older} stay as they are."


def compare(older, newer) -> dict:
    """Section by section, only what differs (screen 53)."""
    changes = [
        {
            "section": name,
            "label": label,
            "before": older.content.get(name),
            "after": newer.content.get(name),
        }
        for name, (label, _) in sections.SECTIONS.items()
        if older.content.get(name) != newer.content.get(name)
    ]
    kept = older.plans.filter(status__in=APPROVED_PLANS).count()
    return {
        "from": older,
        "to": newer,
        "changes": changes,
        "impact": IMPACT.format(number=newer.number)
        + (KEPT.format(count=kept, older=older.number) if kept else ""),
    }
