from django.db.models import Q

from apps.intelligence.models import (
    Audience,
    AudienceKind,
    BrandGuideline,
    Fact,
    FactKey,
    ReviewStatus,
)
from apps.reports.models import Goal
from apps.workspaces.access import accessible_products

# The facts a product cannot be set up without.
REQUIRED_FACTS = (FactKey.PRODUCT_SUMMARY, FactKey.VALUE_PROPOSITION)
PROFILE_FIELDS = ("category", "description", "business_model")


def products(membership, *, status=None, q=""):
    queryset = accessible_products(membership).select_related("onboarding")
    if status:
        queryset = queryset.filter(status=status)
    if q:
        queryset = queryset.filter(Q(name__icontains=q) | Q(domain__icontains=q))
    return queryset


def missing_profile(product) -> list[str]:
    """A product needs a name and either a website or a description of itself."""
    missing = [] if product.name else ["name"]
    absent = [name for name in PROFILE_FIELDS if not getattr(product, name)]
    if not product.website_url and absent:
        by_website = product.onboarding.mode == "website"
        missing += ["website_url"] if by_website else absent
    return missing


def onboarding_steps(product) -> list[dict]:
    """What each step still lacks, computed from the data as it is now."""
    confirmed = set(
        Fact.objects.filter(
            product=product, key__in=REQUIRED_FACTS, status=ReviewStatus.CONFIRMED
        ).values_list("key", flat=True)
    )
    audience = Audience.objects.filter(
        product=product, kind=AudienceKind.PRIMARY, status=ReviewStatus.CONFIRMED
    )
    brand = BrandGuideline.objects.filter(product=product).exclude(tone="")
    missing = {
        1: missing_profile(product),
        2: [],
        3: [key.value for key in REQUIRED_FACTS if key not in confirmed],
        4: [] if audience.exists() else ["primary_audience"],
        5: [] if Goal.objects.filter(product=product).exists() else ["goal"],
        6: [] if brand.exists() else ["tone"],
    }
    missing[7] = [item for fields in missing.values() for item in fields]
    return [{"step": step, "met": not items, "missing": items} for step, items in missing.items()]
