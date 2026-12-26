from django.db.models import Q

from apps.notifications.models import ALWAYS_ON, Category, Notification
from apps.workspaces.access import accessible_products


def inbox(membership):
    """The member's own notifications, without those of products they can no longer see."""
    queryset = Notification.objects.filter(
        recipient_id=membership.user_id, workspace_id=membership.workspace_id
    )
    if not membership.all_products:
        queryset = queryset.filter(Q(product=None) | Q(product__in=accessible_products(membership)))
    return queryset


def preferences(membership) -> list[dict]:
    stored = dict(membership.notification_preferences.values_list("category", "enabled"))
    return [
        {
            "category": category,
            "enabled": category in ALWAYS_ON or stored.get(category, True),
            "locked": category in ALWAYS_ON,
        }
        for category in Category.values
    ]
