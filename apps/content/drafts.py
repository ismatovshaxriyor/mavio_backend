"""Writing posts and versions. This is all a pipeline may do with them: nothing here approves or
publishes. Call every function while the product row is locked.
"""

from django.db.models import Max

from apps.content.models import Content, ContentVersion

MAVIO = "Mavio"


def create(
    product,
    *,
    title,
    body,
    language,
    author,
    created_by_name,
    source,
    run_id=None,
    proposal_id=None,
    notes=(),
    **fields,
) -> Content:
    last = Content.objects.filter(product=product).aggregate(number=Max("number"))["number"]
    content = Content.objects.create(
        product=product,
        number=(last or 0) + 1,
        author=author,
        created_by_name=created_by_name,
        **fields,
    )
    ContentVersion.objects.create(
        content=content,
        number=1,
        title=title,
        body=body,
        language=language,
        author=author,
        created_by_name=created_by_name,
        source=source,
        run_id=run_id,
        proposal_id=proposal_id,
        notes=list(notes),
    )
    return content


def add(content, previous, *, author, created_by_name, source, **changes) -> ContentVersion:
    """`previous` with `changes`, as the next version."""
    values = {
        "title": previous.title,
        "body": previous.body,
        "image": previous.image,
        "language": previous.language,
        "notes": previous.notes,
        "based_on": previous.number,
        **changes,
    }
    version = ContentVersion.objects.create(
        content=content,
        number=content.current_version + 1,
        author=author,
        created_by_name=created_by_name,
        source=source,
        **values,
    )
    content.current_version = version.number
    # A new version is not approved, whoever made it.
    content.approval = None
    content.save(update_fields=["current_version", "approval", "updated_at"])
    return version
