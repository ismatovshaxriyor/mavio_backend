from django.db.models import Count, Exists, OuterRef, Q

from apps.intelligence.models import (
    Audience,
    BrandGuideline,
    Competitor,
    ConflictStatus,
    Fact,
    FactConflict,
    FactKey,
    KnowledgeSource,
    ReviewStatus,
    SourceStatus,
)
from apps.products.selectors import missing_profile
from apps.reports.models import Goal

EXCERPT = 2000
KEY_FACTS = tuple(key for key in FactKey if key != FactKey.OTHER)
# A product without stated limitations is not incomplete.
CHECKLIST_FACTS = tuple(key for key in KEY_FACTS if key != FactKey.LIMITATIONS)


def sources(product, *, type=None, status=None, q=""):
    queryset = (
        KnowledgeSource.objects.filter(product=product)
        .defer("text")
        .annotate(fact_count=Count("facts"))
    )
    if type:
        queryset = queryset.filter(type=type)
    if status:
        queryset = queryset.filter(status=status)
    if q:
        queryset = queryset.filter(Q(label__icontains=q) | Q(url__icontains=q))
    return queryset


def facts(product, *, status=None, key=None):
    open_conflicts = FactConflict.objects.filter(fact=OuterRef("pk"), status=ConflictStatus.OPEN)
    queryset = (
        Fact.objects.filter(product=product)
        .select_related("confirmed_by", "source")
        .defer("source__text")
        .annotate(has_open_conflict=Exists(open_conflicts))
    )
    if status:
        queryset = queryset.filter(status=status)
    if key:
        queryset = queryset.filter(key=key)
    return queryset


def conflicts(product, *, status=ConflictStatus.OPEN):
    return (
        FactConflict.objects.filter(product=product, status=status)
        .select_related("fact", "fact__confirmed_by", "source", "resolved_by")
        .defer("source__text")
    )


def removal_impact(source) -> dict:
    counts = Fact.objects.filter(source=source).aggregate(
        removed=Count("pk", filter=Q(status=ReviewStatus.NEEDS_REVIEW)),
        kept=Count("pk", filter=Q(status=ReviewStatus.CONFIRMED)),
    )
    return {
        "facts_removed": counts["removed"],
        "facts_kept": counts["kept"],
        "conflicts_removed": FactConflict.objects.filter(
            source=source, status=ConflictStatus.OPEN
        ).count(),
    }


def _fact_state(fact) -> str:
    if fact is None:
        return "missing"
    if fact.status != ReviewStatus.CONFIRMED or fact.has_open_conflict:
        return "needs_review"
    if fact.source and fact.source.status == SourceStatus.OUTDATED:
        return "outdated"
    return "confirmed"


def overview(product) -> dict:
    """Screen 25: what is known, what is waiting, and what is still missing."""
    key_facts = list(facts(product).filter(key__in=KEY_FACTS).order_by("created_at"))
    by_key = {fact.key: fact for fact in key_facts}
    audiences = list(Audience.objects.filter(product=product).values_list("status", flat=True))
    competitors = Competitor.objects.filter(product=product).count()
    brand = BrandGuideline.objects.filter(product=product).first()
    states = {"product_profile": "missing" if missing_profile(product) else "confirmed"}
    states.update({key.value: _fact_state(by_key.get(key)) for key in CHECKLIST_FACTS})
    if not audiences:
        states["target_audience"] = "missing"
    elif ReviewStatus.NEEDS_REVIEW in audiences:
        states["target_audience"] = "needs_review"
    else:
        states["target_audience"] = "confirmed"
    states["competitors"] = "confirmed" if competitors else "missing"
    states["brand_voice"] = "confirmed" if brand and brand.tone else "missing"

    fact_counts = Fact.objects.filter(product=product).aggregate(
        confirmed=Count("pk", filter=Q(status=ReviewStatus.CONFIRMED)),
        needs_review=Count("pk", filter=Q(status=ReviewStatus.NEEDS_REVIEW)),
    )
    source_counts = dict.fromkeys(SourceStatus.values, 0)
    source_counts.update(
        KnowledgeSource.objects.filter(product=product)
        .values_list("status")
        .annotate(Count("pk"))
        .order_by()
    )
    return {
        "key_facts": key_facts,
        "primary_goal": Goal.objects.filter(product=product, is_primary=True).first(),
        "tone": brand.tone if brand else "",
        "counts": {
            "sources": sum(source_counts.values()),
            "sources_by_status": source_counts,
            "facts_confirmed": fact_counts["confirmed"],
            "facts_needs_review": fact_counts["needs_review"],
            "open_conflicts": FactConflict.objects.filter(
                product=product, status=ConflictStatus.OPEN
            ).count(),
            "audiences": len(audiences),
            "competitors": competitors,
        },
        "checklist": {
            "completed": sum(state == "confirmed" for state in states.values()),
            "total": len(states),
            "items": [{"key": key, "state": state} for key, state in states.items()],
        },
    }
