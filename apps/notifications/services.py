from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.notifications.models import (
    ALWAYS_ON,
    Notification,
    NotificationPreference,
)
from apps.workspaces.models import Membership
from apps.workspaces.permissions import PERMISSIONS


def notify(
    workspace,
    category,
    title,
    body,
    *,
    permission="workspace.view",
    product=None,
    users=None,
    exclude_user=None,
    target_type="",
    target_id="",
    dedupe_key="",
) -> None:
    """Notify the members who hold `permission`, may see `product` and want the category.

    With `dedupe_key`, repeating the call creates nothing new.
    """
    members = Membership.objects.filter(workspace=workspace, role__in=PERMISSIONS[permission])
    if product is not None:
        members = members.filter(Q(all_products=True) | Q(accesses__product=product))
    if users is not None:
        members = members.filter(user__in=users)
    if exclude_user is not None:
        members = members.exclude(user=exclude_user)
    if category not in ALWAYS_ON:
        members = members.exclude(
            notification_preferences__in=NotificationPreference.objects.filter(
                category=category, enabled=False
            )
        )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient_id=user_id,
                workspace=workspace,
                product=product,
                category=category,
                title=title[:200],
                body=body[:500],
                target_type=target_type,
                target_id=str(target_id),
                dedupe_key=dedupe_key,
            )
            for user_id in members.values_list("user_id", flat=True).distinct()
        ],
        ignore_conflicts=True,
    )


def mark_read(queryset) -> int:
    now = timezone.now()
    return queryset.filter(read_at=None).update(read_at=now, updated_at=now)


@transaction.atomic
def set_preferences(membership, preferences):
    for item in preferences:
        NotificationPreference.objects.update_or_create(
            membership=membership,
            category=item["category"],
            defaults={"enabled": item["enabled"]},
        )
