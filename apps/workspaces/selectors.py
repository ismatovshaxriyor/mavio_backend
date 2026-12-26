from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.products.models import Product
from apps.workspaces.models import Invitation, InvitationStatus, Membership, Role


def memberships_of(user):
    """The user's memberships with the workspace and its owner, for serialization."""
    return (
        Membership.objects.filter(user=user)
        .select_related("workspace")
        .prefetch_related(
            Prefetch(
                "workspace__memberships",
                queryset=Membership.objects.filter(role=Role.OWNER).select_related("user"),
                to_attr="owners",
            )
        )
    )


def members(workspace_id):
    return (
        Membership.objects.filter(workspace_id=workspace_id)
        .select_related("user")
        .prefetch_related("accesses__product")
    )


def invitations(workspace_id, status=None):
    queryset = (
        Invitation.objects.filter(workspace_id=workspace_id)
        .select_related("invited_by")
        .prefetch_related("products")
    )
    now = timezone.now()
    if status == InvitationStatus.PENDING:
        queryset = queryset.filter(status=status, expires_at__gt=now)
    elif status == InvitationStatus.EXPIRED:
        queryset = queryset.filter(
            Q(status=status) | Q(status=InvitationStatus.PENDING, expires_at__lte=now)
        )
    elif status:
        queryset = queryset.filter(status=status)
    return queryset


def invitations_for(user):
    """Invitations waiting for the user's own, verified, address."""
    return (
        Invitation.objects.filter(
            email=user.email, status=InvitationStatus.PENDING, expires_at__gt=timezone.now()
        )
        .select_related("workspace", "invited_by")
        .prefetch_related(Prefetch("products", queryset=Product.objects.order_by("name")))
    )
