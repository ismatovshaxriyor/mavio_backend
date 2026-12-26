from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.content import selectors, telegram
from apps.content.models import (
    IMAGE_SOURCES,
    PostType,
    ProposalStatus,
    SuggestionStatus,
    VersionSource,
    Writer,
)
from apps.content.proposals import KEPT
from apps.core.choices import Language
from apps.integrations import selectors as integrations
from apps.strategy import phrases
from apps.tasks.serializers import AwareDateTimeField
from apps.tracking import links as tracked


class ContentCreateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    body = serializers.CharField(
        allow_blank=True, required=False, trim_whitespace=False, max_length=telegram.MAX_STORED
    )
    task_id = serializers.UUIDField(required=False)
    plan_id = serializers.UUIDField(required=False)
    pillar = serializers.CharField(max_length=100, allow_blank=True, required=False)
    post_type = serializers.ChoiceField(choices=PostType.choices, required=False)


class VersionRequestSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1, help_text="The current version you see.")


class ContentEditSerializer(VersionRequestSerializer):
    title = serializers.CharField(max_length=200, required=False)
    body = serializers.CharField(
        allow_blank=True, required=False, trim_whitespace=False, max_length=telegram.MAX_STORED
    )
    remove_image = serializers.BooleanField(required=False)
    pillar = serializers.CharField(max_length=100, allow_blank=True, required=False)
    post_type = serializers.ChoiceField(choices=PostType.choices, required=False)


class ContentImageSerializer(VersionRequestSerializer):
    file = serializers.FileField()


class RestoreSerializer(VersionRequestSerializer):
    from_version = serializers.IntegerField(min_value=1)


class AcknowledgeSerializer(serializers.Serializer):
    key = serializers.CharField(max_length=80)
    scheduled_at = AwareDateTimeField(
        required=False, help_text="The moment the checks were read for, if you named one."
    )


class GenerateSerializer(serializers.Serializer):
    topic = serializers.CharField(max_length=200, allow_blank=True, default="")
    objective = serializers.CharField(max_length=300, allow_blank=True, default="")
    instructions = serializers.CharField(max_length=1000, allow_blank=True, default="")
    post_type = serializers.ChoiceField(choices=PostType.choices, default=PostType.CUSTOM)
    pillar = serializers.CharField(max_length=100, allow_blank=True, default="")
    task_id = serializers.UUIDField(required=False)
    plan_id = serializers.UUIDField(required=False)
    language = serializers.ChoiceField(choices=Language.choices, required=False)


class ReviseContentSerializer(VersionRequestSerializer):
    instructions = serializers.CharField(max_length=1000)


class SubmitSerializer(VersionRequestSerializer):
    pass


class ApproveSerializer(VersionRequestSerializer):
    scheduled_at = AwareDateTimeField(
        required=False, allow_null=True, help_text="Omit to approve without a time."
    )


class ContentScheduleSerializer(VersionRequestSerializer):
    scheduled_at = AwareDateTimeField()


class RequestChangesSerializer(VersionRequestSerializer):
    comment = serializers.CharField(max_length=1000)


class ContentSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    draft = serializers.IntegerField()
    changes_requested = serializers.IntegerField()
    needs_review = serializers.IntegerField()
    approved = serializers.IntegerField()
    scheduled = serializers.IntegerField()


class ApprovalSerializer(serializers.Serializer):
    version = serializers.IntegerField(source="version.number")
    content_hash = serializers.CharField()
    channel = serializers.CharField()
    scheduled_at = serializers.DateTimeField(allow_null=True)
    approved_by = serializers.CharField(source="approved_by_name")
    approved_at = serializers.DateTimeField(source="created_at")


class ChangeRequestSerializer(serializers.Serializer):
    comment = serializers.CharField()
    requested_by = serializers.CharField()


class ContentFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=selectors.STATUSES, required=False)
    author = serializers.ChoiceField(choices=Writer.choices, required=False)
    plan_id = serializers.UUIDField(required=False)
    task_id = serializers.UUIDField(required=False)
    pillar = serializers.CharField(required=False)
    post_type = serializers.ChoiceField(choices=PostType.choices, required=False)


class ContentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.SerializerMethodField()
    title = serializers.CharField(required=False)
    excerpt = serializers.SerializerMethodField()
    channel = serializers.CharField(help_text="Always `telegram`.")
    post_type = serializers.ChoiceField(choices=PostType.choices)
    pillar = serializers.CharField(allow_blank=True)
    task_id = serializers.UUIDField(allow_null=True)
    plan_id = serializers.UUIDField(allow_null=True)
    current_version = serializers.IntegerField()
    status = serializers.ChoiceField(choices=selectors.STATUSES)
    scheduled_at = serializers.SerializerMethodField()
    timezone = serializers.CharField(
        source="product.timezone", help_text="Show `scheduled_at` in this zone."
    )
    submitted_by = serializers.SerializerMethodField()
    author = serializers.ChoiceField(choices=Writer.choices)
    author_name = serializers.CharField(source="created_by_name")
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_scheduled_at(self, content):
        when = content.approval and content.approval.scheduled_at
        return serializers.DateTimeField().to_representation(when) if when else None

    def get_submitted_by(self, content) -> str | None:
        user = content.submitted_by
        return user.full_name if content.status == "needs_review" and user else None

    def get_number(self, content) -> str:
        return f"CNT-{content.number}"

    def get_excerpt(self, content) -> str:
        return telegram.read(getattr(content, "body", "") or "").text[:200]


class ImageSerializer(serializers.Serializer):
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    size = serializers.IntegerField()
    content_type = serializers.CharField()
    sha256 = serializers.CharField()
    source = serializers.SerializerMethodField(help_text="Drawn by Mavio, or uploaded.")

    @extend_schema_field(serializers.ChoiceField(choices=IMAGE_SOURCES))
    def get_source(self, image):
        return "generated" if image.generated else "uploaded"


class PreviewSerializer(serializers.Serializer):
    """Exactly what would be sent."""

    html = serializers.CharField(allow_blank=True)
    text = serializers.CharField(allow_blank=True)
    length = serializers.IntegerField(help_text="UTF-16 units of `text`.")
    limit = serializers.IntegerField()
    links = serializers.ListField(child=serializers.CharField())


class VersionSummarySerializer(serializers.Serializer):
    number = serializers.IntegerField()
    title = serializers.CharField()
    source = serializers.ChoiceField(choices=VersionSource.choices)
    based_on = serializers.IntegerField(allow_null=True)
    author = serializers.ChoiceField(choices=Writer.choices)
    author_name = serializers.CharField(source="created_by_name")
    created_at = serializers.DateTimeField()


class TrackedInBodySerializer(serializers.Serializer):
    url = serializers.CharField(help_text="As it stands in the text.")
    destination = serializers.CharField(help_text="Where a reader ends up.")
    enabled = serializers.BooleanField()


class VersionSerializer(VersionSummarySerializer):
    body = serializers.CharField(allow_blank=True)
    preview = serializers.SerializerMethodField()
    image = ImageSerializer(allow_null=True)
    language = serializers.CharField()
    content_hash = serializers.SerializerMethodField()
    tracked_links = serializers.SerializerMethodField()
    notes = serializers.ListField(child=serializers.CharField())
    run_id = serializers.UUIDField(allow_null=True)
    proposal_id = serializers.UUIDField(allow_null=True, help_text="The chat card behind it.")

    @extend_schema_field(PreviewSerializer)
    def get_preview(self, version):
        post = telegram.read(version.body)
        return {
            "html": post.html,
            "text": post.text,
            "length": post.length,
            "limit": telegram.limit_for(version.image_id is not None),
            "links": list(post.links),
        }

    @extend_schema_field(TrackedInBodySerializer(many=True))
    def get_tracked_links(self, version):
        return [
            {
                "url": tracked.short_url(link),
                "destination": link.destination,
                "enabled": link.enabled,
            }
            for link in tracked.in_body(version.content.product, version.body)
        ]

    def get_content_hash(self, version) -> str:
        # As an approval made now would have it: with the channel of the product.
        channel_id = integrations.channel_id(version.content.product)
        return selectors.content_hash(version, channel_id)


class ContentDetailSerializer(ContentSerializer):
    version = serializers.SerializerMethodField()
    open_suggestions = serializers.SerializerMethodField()
    open_image_proposals = serializers.SerializerMethodField()
    approval = ApprovalSerializer(allow_null=True)
    change_request = serializers.SerializerMethodField()

    @extend_schema_field(ChangeRequestSerializer(allow_null=True))
    def get_change_request(self, content):
        if content.status != "changes_requested":
            return None
        return {"comment": content.changes_note, "requested_by": content.changes_by_name}

    def get_excerpt(self, content) -> str:
        version = selectors.version(content, content.current_version)
        return telegram.read(version.body).text[:200]

    @extend_schema_field(VersionSerializer)
    def get_version(self, content):
        return VersionSerializer(selectors.version(content, content.current_version)).data

    def get_open_suggestions(self, content) -> list[str]:
        waiting = (SuggestionStatus.PENDING, SuggestionStatus.READY)
        return [
            str(pk)
            for pk in content.suggestions.filter(
                status__in=waiting, base_version=content.current_version
            )
            .order_by("-created_at")
            .values_list("pk", flat=True)
        ]

    def get_open_image_proposals(self, content) -> list[str]:
        waiting = (ProposalStatus.PENDING, ProposalStatus.READY, ProposalStatus.NEEDS_PHOTO)
        found = content.image_proposals.filter(status__in=waiting).order_by("-created_at")
        return [str(pk) for pk in found.values_list("pk", flat=True)]


class IssueSerializer(serializers.Serializer):
    key = serializers.CharField()
    code = serializers.CharField()
    level = serializers.ChoiceField(choices=["blocking", "warning"])
    topic = serializers.CharField(
        allow_null=True,
        help_text="Of `sensitive_topic`: health, money, promise, comparison or legal.",
    )
    detail = serializers.CharField(allow_blank=True)
    fact_id = serializers.UUIDField(allow_null=True, help_text="Of `fact_contradiction`.")
    fact = serializers.CharField(allow_null=True, help_text="What the fact says.")
    quote = serializers.CharField(
        allow_null=True, help_text="Of the post; null when it is the time of going out."
    )
    acknowledged_by = serializers.CharField(allow_null=True)


class FactCheckSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["checked", "running", "not_checked", "failed"])
    reason = serializers.CharField(allow_null=True)
    checked_at = serializers.DateTimeField(allow_null=True)
    planned_for = serializers.DateTimeField(allow_null=True)


class PlannedSerializer(serializers.Serializer):
    scheduled_at = AwareDateTimeField(required=False, help_text="The moment you have in mind.")


class FactCheckRequestSerializer(VersionRequestSerializer, PlannedSerializer):
    pass


class ChecksSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    blocking = serializers.IntegerField()
    warnings_open = serializers.IntegerField()
    items = IssueSerializer(many=True)
    fact_check = FactCheckSerializer()


class ComparisonSerializer(serializers.Serializer):
    def get_fields(self):
        return {
            "from": VersionSerializer(),
            "to": VersionSerializer(),
            "title_changed": serializers.BooleanField(),
            "body_changed": serializers.BooleanField(),
            "image_changed": serializers.BooleanField(),
            "diff": serializers.ListField(child=serializers.CharField()),
        }


class ContentSuggestionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=SuggestionStatus.choices)
    base_version = serializers.IntegerField()
    instructions = serializers.CharField()
    title = serializers.CharField(allow_blank=True)
    body = serializers.CharField(allow_blank=True)
    notes = serializers.ListField(child=serializers.CharField())
    run_id = serializers.UUIDField(allow_null=True)
    created_at = serializers.DateTimeField()


class ImageProposalRequestSerializer(VersionRequestSerializer):
    wish = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        help_text="What the person would like to see, in their own words and any language.",
    )


class ImageProposalSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=ProposalStatus.choices)
    base_version = serializers.IntegerField(help_text="The version it was made from.")
    outdated = serializers.SerializerMethodField(help_text="The post has changed since.")
    wish = serializers.CharField(allow_blank=True)
    notes = serializers.SerializerMethodField(help_text="Show these with the picture.")
    image = ImageSerializer(allow_null=True)
    caption_length = serializers.SerializerMethodField()
    caption_limit = serializers.SerializerMethodField()
    fits_caption = serializers.SerializerMethodField(
        help_text="Whether the current text still fits once a picture is on the post."
    )
    run_id = serializers.UUIDField(allow_null=True)
    created_at = serializers.DateTimeField()
    expires_at = serializers.SerializerMethodField()

    def _length(self, proposal) -> int:
        content = proposal.content
        version = selectors.version(content, content.current_version)
        return telegram.read(version.body).length

    def get_outdated(self, proposal) -> bool:
        return proposal.base_version != proposal.content.current_version

    def get_notes(self, proposal) -> list[str]:
        return [phrases.text(proposal.language, key) for key in proposal.notes]

    def get_caption_length(self, proposal) -> int:
        return self._length(proposal)

    def get_caption_limit(self, proposal) -> int:
        return telegram.limit_for(True)

    def get_fits_caption(self, proposal) -> bool:
        return self._length(proposal) <= telegram.limit_for(True)

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_expires_at(self, proposal):
        if proposal.status == ProposalStatus.ACCEPTED:
            return None
        return serializers.DateTimeField().to_representation(proposal.created_at + KEPT)
