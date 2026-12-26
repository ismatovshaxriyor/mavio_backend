from django.db.models import Count, Q

from apps.audit.models import AuditEvent
from apps.integrations.models import ConnectionStatus, TelegramConnection
from apps.products.models import ProductStatus
from apps.publishing.models import Publication, PublicationStatus
from apps.tracking import links
from apps.workspaces.access import accessible_products
from apps.workspaces.permissions import has_permission

_WAITING = (
    PublicationStatus.FAILED,
    PublicationStatus.BLOCKED,
    PublicationStatus.UNCERTAIN,
    PublicationStatus.OVERDUE,
)
_BROKEN = (
    ConnectionStatus.AUTH_FAILED,
    ConnectionStatus.PERMISSION_MISSING,
    ConnectionStatus.DEGRADED,
)
_ABSENT = ("not_connected", ConnectionStatus.DISCONNECTED, ConnectionStatus.INCOMPLETE)
# A channel to approve for. A degraded connection is one that is expected to come back.
USABLE = (ConnectionStatus.CONNECTED, ConnectionStatus.DEGRADED)


def connection(product) -> TelegramConnection | None:
    return TelegramConnection.objects.filter(product=product).first()


def with_telegram(products) -> list:
    """The products with what `telegram_state` and `is_broken` read."""
    return list(products.select_related("telegram", "onboarding"))


def telegram_state(product) -> dict:
    """For a product from `with_telegram`."""
    found = getattr(product, "telegram", None)
    status = found.status if found and found.bot_id else "not_connected"
    return {
        "status": status,
        "connected": bool(found and found.channel_id and status in USABLE),
        "channel_title": (found.channel_title or None) if found else None,
        "channel_username": (found.channel_username or None) if found else None,
        "failure_code": (found.failure_code or None) if found else None,
    }


def is_broken(product) -> bool:
    return telegram_state(product)["status"] in _BROKEN


def channel_id(product) -> int | None:
    """The channel the product publishes to, also while the connection is broken."""
    found = connection(product)
    return found.channel_id if found else None


def can_schedule(product) -> bool:
    found = connection(product)
    return bool(found and found.channel_id and found.status in USABLE)


KINDS = {
    "publications": Q(action__startswith="publication."),
    "checks": Q(action__in=["telegram.verified", "telegram.health_changed", "telegram.test_post"]),
    "configuration": Q(
        action__in=[
            "telegram.token_saved",
            "telegram.channel_saved",
            "telegram.preferences_saved",
            "telegram.disconnected",
        ]
    ),
}


def activity(product, kind=None):
    events = AuditEvent.objects.filter(product=product).filter(
        Q(action__startswith="telegram.") | Q(action__startswith="publication.")
    )
    return events.filter(KINDS[kind]) if kind else events


def health(membership) -> dict:
    """Every product the member may see, with what needs a person. No tokens, no bot data."""
    products = accessible_products(membership).filter(status=ProductStatus.ACTIVE)
    products = products.select_related("telegram", "tracking").order_by("name", "pk")
    waiting = dict(
        Publication.objects.filter(product__in=products, status__in=_WAITING)
        .values_list("product")
        .annotate(Count("pk"))
    )
    rows = []
    for product in products:
        found = getattr(product, "telegram", None)
        linked = getattr(product, "tracking", None)
        state = found.status if found and found.bot_id else "not_connected"
        stuck = waiting.get(product.pk, 0)
        rows.append(
            {
                "product_id": product.pk,
                "name": product.name,
                "telegram_status": state,
                "channel_title": (found.channel_title or None) if found else None,
                "channel_username": (found.channel_username or None) if found else None,
                "failure_code": (found.failure_code or None) if found else None,
                "checked_at": found.checked_at if found else None,
                "posts_needing_attention": stuck,
                "tracking_status": _tracking_status(linked),
                "tracking_destination": linked.destination_url if linked else None,
                "needs_attention": state in _BROKEN or stuck > 0,
            }
        )
    return {
        "total": len(rows),
        "connected": sum(r["telegram_status"] == ConnectionStatus.CONNECTED for r in rows),
        "needs_attention": sum(r["needs_attention"] for r in rows),
        "not_connected": sum(r["telegram_status"] in _ABSENT for r in rows),
        "can_manage": has_permission(membership.role, "integrations.manage"),
        "products": rows,
    }


def _tracking_status(tracking) -> str:
    if tracking is None or not links.configured():
        return "not_configured"
    return "active" if tracking.enabled else "disabled"
