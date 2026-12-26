from django.db.models import Q

from apps.audit.models import AuditEvent
from apps.workspaces.access import accessible_products


def events(membership, *, actor_type=None, action=None, product=None, start=None, end=None):
    queryset = AuditEvent.objects.filter(workspace_id=membership.workspace_id)
    if not membership.all_products:
        queryset = queryset.filter(
            Q(product_scoped=False) | Q(product__in=accessible_products(membership))
        )
    filters = {
        "actor_type": actor_type,
        "action": action,
        "product_id": product,
        "created_at__gte": start,
        "created_at__lte": end,
    }
    return queryset.filter(**{name: value for name, value in filters.items() if value is not None})
