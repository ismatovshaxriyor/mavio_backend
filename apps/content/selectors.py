"""Read queries of posts."""

import difflib
import hashlib
import json

from django.db.models import Case, CharField, Count, Exists, F, OuterRef, Q, Subquery, Value, When
from django.http import Http404

from apps.agent.models import AgentRun
from apps.content import telegram
from apps.content.models import Content, ContentBrief, ContentVersion
from apps.publishing.models import Publication

GENERATE, REVISE, DRAW = "generate_content", "revise_content", "draw_image"


STATUSES = ("draft", "changes_requested", "needs_review", "approved", "scheduled", "published")
# From what is stored.
_STATUS = Case(
    When(
        Exists(Publication.objects.filter(content=OuterRef("pk"), status="published")),
        then=Value("published"),
    ),
    When(approval__scheduled_at__isnull=False, then=Value("scheduled")),
    When(approval__isnull=False, then=Value("approved")),
    When(submitted_version=F("current_version"), then=Value("needs_review")),
    When(changes_version=F("current_version"), then=Value("changes_requested")),
    default=Value("draft"),
    output_field=CharField(),
)


def summary(product) -> dict:
    """The counters of the content screens."""
    rows = Content.objects.filter(product=product).annotate(status=_STATUS)
    return rows.aggregate(
        total=Count("pk"),
        **{name: Count("pk", filter=Q(status=name)) for name in STATUSES},
    )


def scheduled(product, start, end):
    """Posts that are to go out in this span, for the calendar."""
    current = ContentVersion.objects.filter(
        content=OuterRef("pk"), number=OuterRef("current_version")
    )
    return (
        Content.objects.filter(
            product=product,
            approval__scheduled_at__gte=start,
            approval__scheduled_at__lt=end,
        )
        .select_related("approval")
        .annotate(title=Subquery(current.values("title")[:1]))
        .order_by("approval__scheduled_at", "number")
    )


def contents(product, **filters):
    current = ContentVersion.objects.filter(
        content=OuterRef("pk"), number=OuterRef("current_version")
    )
    return (
        Content.objects.filter(product=product)
        .annotate(status=_STATUS)
        .filter(**{name: value for name, value in filters.items() if value is not None})
        .select_related("task", "plan", "approval__version", "product", "submitted_by")
        .annotate(
            title=Subquery(current.values("title")[:1]),
            body=Subquery(current.values("body")[:1]),
        )
        .order_by("-updated_at", "-number")
    )


def versions(content):
    return (
        content.versions.select_related("image", "content")
        .prefetch_related("acknowledgements")
        .order_by("-number")
    )


def version(content, number) -> ContentVersion:
    found = versions(content).filter(number=number).first()
    if found is None:
        raise Http404
    return found


def content_hash(version, channel_id=None) -> str:
    """Of everything that would be published: the text as sent with its formatting and links,
    the bytes of the image and the channel."""
    parts = {
        "channel": version.content.channel,
        "parse_mode": "HTML",
        "text": version.body,
        "image": version.image.sha256 if version.image else None,
    }
    if channel_id is not None:  # absent, not empty: hashes made without one stay true
        parts["channel_id"] = channel_id
    canonical = json.dumps(
        parts,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def compare(older, newer) -> dict:
    lines = [telegram.read(v.body).text.splitlines() for v in (older, newer)]
    images = [v.image.sha256 if v.image else None for v in (older, newer)]
    return {
        "from": older,
        "to": newer,
        "title_changed": older.title != newer.title,
        "body_changed": older.body != newer.body,
        "image_changed": images[0] != images[1],
        "diff": list(difflib.unified_diff(*lines, lineterm="", n=2))[2:],
    }


def task_run(product, task_id) -> AgentRun | None:
    """The latest run that wrote, or is writing, for a task."""
    run_id = (
        ContentBrief.objects.filter(product=product, config__task_id=str(task_id))
        .exclude(run_id=None)
        .order_by("-created_at")
        .values_list("run_id", flat=True)
        .first()
    )
    if run_id is None:
        return None
    return AgentRun.objects.prefetch_related("stages").filter(pk=run_id).first()
