from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.choices import Language
from apps.core.models import TimeStampedUUIDModel
from apps.core.validators import validate_timezone


class Role(models.TextChoices):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


# Ownership moves only by transfer, never by invitation or role change.
ASSIGNABLE_ROLES = [(role.value, role.label) for role in (Role.ADMIN, Role.EDITOR, Role.VIEWER)]


class Workspace(TimeStampedUUIDModel):
    name = models.CharField(max_length=100)
    default_language = models.CharField(max_length=5, choices=Language, default=Language.EN_US)
    default_timezone = models.CharField(
        max_length=64, default="UTC", validators=[validate_timezone]
    )

    def __str__(self):
        return self.name


class Membership(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, models.CASCADE, related_name="memberships")
    # A user with memberships cannot be deleted: a workspace must not lose its owner.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="memberships")
    role = models.CharField(max_length=6, choices=Role)
    all_products = models.BooleanField(default=False)
    joined_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"], name="workspaces_membership_unique"
            ),
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(role="owner"),
                name="workspaces_one_owner",
            ),
            models.CheckConstraint(
                condition=~models.Q(role="owner") | models.Q(all_products=True),
                name="workspaces_owner_has_all_products",
            ),
        ]


class ProductAccess(TimeStampedUUIDModel):
    membership = models.ForeignKey(Membership, models.CASCADE, related_name="accesses")
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="accesses")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["membership", "product"], name="workspaces_productaccess_unique"
            ),
        ]


class InvitationStatus(models.TextChoices):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


class Invitation(TimeStampedUUIDModel):
    workspace = models.ForeignKey(Workspace, models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=6, choices=ASSIGNABLE_ROLES)
    all_products = models.BooleanField(default=False)
    products = models.ManyToManyField("products.Product", blank=True, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=8, choices=InvitationStatus, default=InvitationStatus.PENDING
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+"
    )
    expires_at = models.DateTimeField()
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "email"],
                condition=models.Q(status="pending"),
                name="workspaces_one_pending_invitation",
            ),
        ]

    @property
    def effective_status(self) -> str:
        if self.status == InvitationStatus.PENDING and self.expires_at <= timezone.now():
            return InvitationStatus.EXPIRED
        return self.status
