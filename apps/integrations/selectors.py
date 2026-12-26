from django.db.models import Q

from apps.audit.models import AuditEvent
from apps.integrations.models import ConnectionStatus, TelegramConnection

# A channel to approve for. A degraded connection is one that is expected to come back.
USABLE = (ConnectionStatus.CONNECTED, ConnectionStatus.DEGRADED)


def connection(product) -> TelegramConnection | None:
    return TelegramConnection.objects.filter(product=product).first()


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
