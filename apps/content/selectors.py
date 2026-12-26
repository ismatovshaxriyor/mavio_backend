"""Read queries of posts."""

import difflib
import hashlib
import json

from django.db.models import OuterRef, Subquery
from django.http import Http404

from apps.content import telegram
from apps.content.models import Content, ContentVersion

GENERATE, REVISE = "generate_content", "revise_content"


def contents(product, **filters):
    current = ContentVersion.objects.filter(
        content=OuterRef("pk"), number=OuterRef("current_version")
    )
    return (
        Content.objects.filter(product=product)
        .filter(**{name: value for name, value in filters.items() if value is not None})
        .select_related("task", "plan")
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


def content_hash(version) -> str:
    """Of everything that would be published: the text as sent with its formatting and links,
    the bytes of the image and the channel."""
    canonical = json.dumps(
        {
            "channel": version.content.channel,
            "parse_mode": "HTML",
            "text": version.body,
            "image": version.image.sha256 if version.image else None,
        },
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
