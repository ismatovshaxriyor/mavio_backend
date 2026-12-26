"""Ending an approval. Taking one away is always safe, so anything may call it; giving one is in
`approval`, which no pipeline imports. Call under the product lock."""

from apps.audit.models import Action
from apps.audit.services import record
from apps.content.models import Content
from apps.publishing import schedule as publications
from apps.tasks import states
from apps.tasks.models import CLOSED, Task, TaskType


def audit(product, content, action, summary, *, user, ip=None, metadata=None) -> None:
    # Numbers only: no text of the post.
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=content,
        target_label=f"CNT-{content.number}",
        summary=f"{summary} CNT-{content.number} of {product.name}",
        metadata=metadata,
        product=product,
    )


def _release(product, task_id, actor_name) -> None:
    """A publishing task's time is approved through its post; without one it waits again."""
    task = Task.objects.get(pk=task_id)
    if task.type != TaskType.PUBLISHING or task.status in CLOSED:
        return
    task.approved_for, task.approved_by_name = None, ""
    blocked = task.pk in states.blocked_ids(product)
    states.move(task, states.resting(task, blocked), "approval_ended", actor_name)


def void(
    product, content, *, user, ip=None, action=Action.CONTENT_APPROVAL_ENDED, release=True
) -> bool:
    """End the approval of a post, and with it its place on the schedule. `release` is False
    where the caller changes the task's time or state itself."""
    approval = content.approval
    if approval is None:
        return False
    publications.stop(content)  # refused once the post may be out
    content.approval = None
    content.save(update_fields=["approval", "updated_at"])
    if release and approval.scheduled_at and content.task_id:
        _release(product, content.task_id, user.full_name)
    audit(
        product,
        content,
        action,
        "Took off the schedule" if approval.scheduled_at else "Ended the approval of",
        user=user,
        ip=ip,
        metadata={"version": approval.version.number},
    )
    return True


def void_for_task(product, task, *, user, ip=None, timed_only=False) -> None:
    posts = Content.objects.filter(task=task).exclude(approval=None)
    if timed_only:
        posts = posts.exclude(approval__scheduled_at=None)
    for content in posts.select_related("approval__version"):
        void(product, content, user=user, ip=ip, release=False)
