"""Posts and their versions. A version never changes (migration 0002): every edit makes a new
one. Every write happens while the product row is locked."""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedUUIDModel


class PostType(models.TextChoices):
    ANNOUNCEMENT = "announcement"
    EDUCATIONAL = "educational"
    FEATURE_SPOTLIGHT = "feature_spotlight"
    FOUNDER_TIP = "founder_tip"
    CUSTOMER_STORY = "customer_story"
    PROMOTIONAL = "promotional"
    COMMUNITY = "community"
    CUSTOM = "custom"


class Writer(models.TextChoices):
    PERSON = "person"
    MAVIO = "mavio"


class VersionSource(models.TextChoices):
    MANUAL = "manual"  # the first version, written by hand
    EDIT = "edit"
    GENERATED = "generated"
    REVISION = "revision"  # an accepted suggestion
    RESTORE = "restore"
    DUPLICATE = "duplicate"
    IMAGE = "image"
    LINKS = "links"  # the links were replaced by tracked ones


# Where the pixels of an image came from.
IMAGE_SOURCES = ("generated", "uploaded")


class Content(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="content")
    number = models.PositiveIntegerField()  # per product, shown as CNT-n
    task = models.ForeignKey("tasks.Task", models.RESTRICT, null=True, related_name="posts")
    plan = models.ForeignKey(
        "strategy.WeeklyPlan", models.RESTRICT, null=True, related_name="posts"
    )
    pillar = models.CharField(max_length=100, blank=True)
    post_type = models.CharField(max_length=20, choices=PostType, default=PostType.CUSTOM)
    channel = models.CharField(max_length=8, default="telegram")
    current_version = models.PositiveIntegerField(default=1)
    author = models.CharField(max_length=6, choices=Writer)
    created_by_name = models.CharField(max_length=150)
    # Review. A version number that is not the current one means nothing any more.
    submitted_version = models.PositiveIntegerField(null=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+"
    )
    changes_version = models.PositiveIntegerField(null=True)
    changes_note = models.CharField(max_length=1000, blank=True)
    changes_by_name = models.CharField(max_length=150, blank=True)
    # The approval in force, always of the current version (migration 0004).
    approval = models.ForeignKey("Approval", models.SET_NULL, null=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "number"], name="content_number"),
            models.CheckConstraint(condition=Q(channel="telegram"), name="content_channel"),
        ]

    def __str__(self):
        return f"CNT-{self.number} of {self.product_id}"


class ContentImage(TimeStampedUUIDModel):
    """The stored bytes of one upload. Versions point at it; it never changes."""

    content = models.ForeignKey(Content, models.CASCADE, related_name="images")
    file = models.CharField(max_length=100)  # name in the private storage
    sha256 = models.CharField(max_length=64)
    content_type = models.CharField(max_length=20)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveIntegerField()
    # Drawn by Mavio and not uploaded, and by which run.
    generated = models.BooleanField(default=False, db_default=False)
    run_id = models.UUIDField(null=True)

    def __str__(self):
        return self.file


class ContentVersion(TimeStampedUUIDModel):
    content = models.ForeignKey(Content, models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=200)  # a name for the list; never sent
    body = models.TextField(blank=True)  # canonical Telegram HTML, see `telegram`
    image = models.ForeignKey(ContentImage, models.RESTRICT, null=True, related_name="+")
    language = models.CharField(max_length=5)
    author = models.CharField(max_length=6, choices=Writer)
    created_by_name = models.CharField(max_length=150)
    source = models.CharField(max_length=10, choices=VersionSource)
    based_on = models.PositiveIntegerField(null=True)  # a version number of the same post
    run_id = models.UUIDField(null=True)
    proposal_id = models.UUIDField(null=True)  # the chat card it was confirmed from
    notes = models.JSONField(default=list)  # what the reviewer should check

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["content", "number"], name="content_version_number")
        ]

    def __str__(self):
        return f"v{self.number} of {self.content_id}"


class Acknowledgement(TimeStampedUUIDModel):
    """A person saw one warning of one version. It never changes."""

    version = models.ForeignKey(ContentVersion, models.CASCADE, related_name="acknowledgements")
    key = models.CharField(max_length=80)  # names the warning and what it is about
    by_name = models.CharField(max_length=150)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["version", "key"], name="content_acknowledged_once")
        ]

    def __str__(self):
        return f"{self.key} of {self.version_id}"


class Approval(TimeStampedUUIDModel):
    """A person approved one version, for one channel and time. It never changes; `created_at`
    is when."""

    content = models.ForeignKey(Content, models.CASCADE, related_name="approvals")
    version = models.ForeignKey(ContentVersion, models.CASCADE, related_name="+")
    content_hash = models.CharField(max_length=64)
    channel = models.CharField(max_length=8)
    # The id Telegram gave the channel. Empty for an approval without a time made before a
    # channel was connected.
    channel_id = models.BigIntegerField(null=True)
    scheduled_at = models.DateTimeField(null=True)
    approver_id = models.UUIDField()
    approved_by_name = models.CharField(max_length=150)

    def __str__(self):
        return f"approval of {self.version_id}"


class SuggestionStatus(models.TextChoices):
    PENDING = "pending"
    READY = "ready"
    ACCEPTED = "accepted"
    DISCARDED = "discarded"


class ContentSuggestion(TimeStampedUUIDModel):
    """A text Mavio proposes. It changes nothing until a person accepts it."""

    content = models.ForeignKey(Content, models.CASCADE, related_name="suggestions")
    base_version = models.PositiveIntegerField()
    instructions = models.CharField(max_length=1000)
    status = models.CharField(
        max_length=9, choices=SuggestionStatus, default=SuggestionStatus.PENDING
    )
    title = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)
    notes = models.JSONField(default=list)
    run_id = models.UUIDField(null=True)

    def __str__(self):
        return f"suggestion for {self.content_id}"


class ContentBrief(TimeStampedUUIDModel):
    """What a generation was asked for, and the post it writes."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    content = models.ForeignKey(Content, models.CASCADE, null=True, related_name="+")
    config = models.JSONField()
    requested_by_name = models.CharField(max_length=150)
    run_id = models.UUIDField(null=True)

    def __str__(self):
        return f"brief of {self.product_id}"


class FactCheckStatus(models.TextChoices):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class FactCheck(TimeStampedUUIDModel):
    """Whether one version, going out at one moment, disagrees with the facts as they were.
    Another version, moment or set of facts has not been checked."""

    version = models.ForeignKey(ContentVersion, models.CASCADE, related_name="fact_checks")
    moment = models.CharField(max_length=32, blank=True)  # UTC, to the minute; empty: none
    facts_hash = models.CharField(max_length=64)
    language = models.CharField(max_length=5)  # of the sentences
    status = models.CharField(max_length=7, choices=FactCheckStatus, default=FactCheckStatus.QUEUED)
    # [{quote (null: the moment), fact_id, fact, note}], each verified by code
    findings = models.JSONField(default=list)
    error_code = models.CharField(max_length=40, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["version", "moment", "facts_hash"], name="content_fact_check_once"
            )
        ]

    def __str__(self):
        return f"fact check of {self.version_id}"


class ProposalStatus(models.TextChoices):
    PENDING = "pending"
    READY = "ready"
    NEEDS_PHOTO = "needs_photo"  # nothing was drawn: a real photo is wanted
    FAILED = "failed"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"


class ContentImageProposal(TimeStampedUUIDModel):
    """A picture Mavio proposes. It changes nothing until a person accepts it."""

    content = models.ForeignKey(Content, models.CASCADE, related_name="image_proposals")
    base_version = models.PositiveIntegerField()
    wish = models.CharField(max_length=500, blank=True)
    language = models.CharField(max_length=5)
    status = models.CharField(max_length=11, choices=ProposalStatus, default=ProposalStatus.PENDING)
    image = models.ForeignKey(ContentImage, models.SET_NULL, null=True, related_name="+")
    notes = models.JSONField(default=list)  # keys of fixed sentences, never a model's words
    requested_by_name = models.CharField(max_length=150)
    run_id = models.UUIDField(null=True)

    def __str__(self):
        return f"image proposal for {self.content_id}"
