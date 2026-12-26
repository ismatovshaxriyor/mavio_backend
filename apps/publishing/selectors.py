from django.db.models import Q
from django.utils import timezone

from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Status


def publications(product, *, status=None, content=None):
    found = Publication.objects.filter(product=product).select_related(
        "content", "version", "approval"
    )
    if status:
        found = found.filter(status=status)
    if content:
        found = found.filter(content_id=content)
    return found


def missed(product):
    """What a resume would leave for a person: overdue, or due and held back."""
    due = Q(status__in=(Status.SCHEDULED, Status.VALIDATING), scheduled_at__lte=timezone.now())
    return publications(product).filter(Q(status=Status.OVERDUE) | due).order_by("scheduled_at")
