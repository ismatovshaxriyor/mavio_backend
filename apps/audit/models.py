import uuid

from django.conf import settings
from django.db import models


class ActorType(models.TextChoices):
    HUMAN = "human"
    AGENT = "agent"
    SYSTEM = "system"


class Action(models.TextChoices):
    WORKSPACE_CREATED = "workspace.created"
    WORKSPACE_UPDATED = "workspace.updated"
    MEMBER_INVITED = "member.invited"
    INVITATION_RESENT = "invitation.resent"
    INVITATION_REVOKED = "invitation.revoked"
    MEMBER_JOINED = "member.joined"
    MEMBER_ROLE_CHANGED = "member.role_changed"
    MEMBER_ACCESS_CHANGED = "member.access_changed"
    MEMBER_REMOVED = "member.removed"
    MEMBER_LEFT = "member.left"
    OWNERSHIP_TRANSFERRED = "ownership.transferred"
    PRODUCT_CREATED = "product.created"
    PRODUCT_UPDATED = "product.updated"
    PRODUCT_ARCHIVED = "product.archived"
    PRODUCT_RESTORED = "product.restored"
    PRODUCT_DELETED = "product.deleted"
    SOURCE_ADDED = "source.added"
    SOURCE_REMOVED = "source.removed"
    FACT_CONFIRMED = "fact.confirmed"
    CONFLICT_RESOLVED = "conflict.resolved"
    ONBOARDING_FINISHED = "onboarding.finished"
    GOAL_CHANGED = "goal.changed"
    BRAND_CHANGED = "brand.changed"
    BUDGET_CHANGED = "budget.changed"
    TELEGRAM_TOKEN_SAVED = "telegram.token_saved"  # noqa: S105
    TELEGRAM_CHANNEL_SAVED = "telegram.channel_saved"
    TELEGRAM_VERIFIED = "telegram.verified"
    TELEGRAM_HEALTH_CHANGED = "telegram.health_changed"
    TELEGRAM_TEST_POST = "telegram.test_post"
    TELEGRAM_PREFERENCES_SAVED = "telegram.preferences_saved"
    TELEGRAM_DISCONNECTED = "telegram.disconnected"
    PUBLICATION_PUBLISHED = "publication.published"
    PUBLICATION_FAILED = "publication.failed"
    PUBLICATION_BLOCKED = "publication.blocked"
    PUBLICATION_UNCERTAIN = "publication.uncertain"
    PUBLICATION_MARKED_PUBLISHED = "publication.marked_published"
    PUBLICATION_CONFIRMED_NOT_SENT = "publication.confirmed_not_sent"
    TRACKING_SAVED = "tracking.saved"
    LINK_ENABLED = "tracking.link_enabled"
    LINK_DISABLED = "tracking.link_disabled"
    AGENT_PAUSED = "agent.paused"
    AGENT_RESUMED = "agent.resumed"
    STRATEGY_APPROVED = "strategy.approved"
    STRATEGY_REJECTED = "strategy.rejected"
    PLAN_APPROVED = "weekly_plan.approved"
    PLAN_REJECTED = "weekly_plan.rejected"
    PLAN_PAUSED = "weekly_plan.paused"
    PLAN_RESUMED = "weekly_plan.resumed"
    TASK_APPROVED = "task.approved"
    TASK_CANCELLED = "task.cancelled"
    CONTENT_SUBMITTED = "content.submitted"
    CONTENT_APPROVED = "content.approved"
    CONTENT_CHANGES_REQUESTED = "content.changes_requested"
    CONTENT_SCHEDULED = "content.scheduled"
    CONTENT_UNSCHEDULED = "content.unscheduled"
    CONTENT_APPROVAL_ENDED = "content.approval_ended"
    PROPOSAL_CONFIRMED = "proposal.confirmed"


class AuditEvent(models.Model):
    """Append-only: a database trigger rejects every update and delete (migration 0003)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("workspaces.Workspace", models.PROTECT, related_name="+")
    actor_type = models.CharField(max_length=6, choices=ActorType)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+"
    )
    actor_label = models.CharField(max_length=150)
    action = models.CharField(max_length=40, choices=Action)
    target_type = models.CharField(max_length=40)
    target_id = models.CharField(max_length=40)
    target_label = models.CharField(max_length=254)
    summary = models.CharField(max_length=500)
    metadata = models.JSONField(default=dict)
    product = models.ForeignKey("products.Product", models.SET_NULL, null=True, related_name="+")
    # Stays true when the product is deleted and `product` becomes null, so those events do not
    # become visible to members who could not see the product.
    product_scoped = models.BooleanField(default=False, db_default=False)
    ip = models.GenericIPAddressField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["workspace", "-created_at"], name="audit_ws_time")]

    def __str__(self):
        return f"{self.action} {self.target_label}"
