"""Review, approval and scheduling. Only a person gets here: no pipeline or agent module
imports this one (tests/test_content_approval.py).

An approval is of one exact version: its content hash, channel, time and who. The row never
changes; the post points at the one in force. Every function takes the product lock, so an edit,
a second approval or a cancelled task cannot slip in between the checks and the decision.

An approval with a time needs a connected channel and holds the id Telegram gave it, also in
the hash; it makes a publication. `apps.publishing.dispatch` asks `publishable` under the
product lock just before sending, and adds its own checks.
"""

from django.db.models import F
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action
from apps.content import checks, factcheck, selectors
from apps.content.models import Approval, Content
from apps.content.voiding import audit, void
from apps.core.errors import APIError
from apps.integrations import selectors as integrations
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.products.locking import product_write
from apps.publishing import schedule as publications
from apps.strategy.models import PlanStatus
from apps.tasks import states
from apps.tasks.models import Task, TaskStatus, TaskType
from apps.workspaces.permissions import has_permission


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def _load(product, content_id, version) -> tuple[Content, object]:
    content = (
        Content.objects.select_related("approval__version", "task", "plan")
        .filter(pk=content_id, product=product)
        .first()
    )
    if content is None:
        raise Http404
    if content.current_version != version:
        raise _conflict(
            "version_conflict",
            "The post was changed meanwhile. Load it again.",
            {"current_version": content.current_version},
        )
    return content, content.versions.select_related("image", "content__product").get(number=version)


def _tell(product, content, title, *, user, users=None, permission="workspace.view", key):
    notify(
        product.workspace,
        Category.APPROVAL,
        title,
        f"CNT-{content.number} of {product.name}",
        product=product,
        permission=permission,
        users=users,
        exclude_user=user,
        target_type="content",
        target_id=content.pk,
        dedupe_key=key,
    )


def submit(user, product_id, content_id, *, ip, version) -> Content:
    with product_write(user, product_id, "content.edit") as product:
        content, current = _load(product, content_id, version)
        if content.approval:
            raise _conflict("already_approved", "This version is approved already.")
        if content.submitted_version == current.number:
            return content
        if not current.body and current.image_id is None:
            raise _conflict("content_empty", "There is nothing to review yet.")
        content.submitted_version = current.number
        content.submitted_by = user
        content.changes_version, content.changes_note = None, ""
        content.save()
        factcheck.request(current, factcheck.planned(content), user)
        if content.task_id:
            states.post_changed(product, content.task_id, user.full_name)
        audit(
            product,
            content,
            Action.CONTENT_SUBMITTED,
            "Submitted for review",
            user=user,
            ip=ip,
            metadata={"version": current.number},
        )
        _tell(
            product,
            content,
            "A post waits for your review",
            user=user,
            permission="content.approve",
            key=f"content-review-{content.pk}-{current.number}",
        )
    return content


def withdraw(user, product_id, content_id, *, ip, version) -> Content:
    """Take back a submitted post; with `content.approve`, also an approval."""
    with product_write(user, product_id, "content.edit") as product:
        content, current = _load(product, content_id, version)
        if content.approval:
            if not has_permission(product.membership.role, "content.approve"):
                raise APIError(
                    "permission_denied",
                    "Your role does not allow this action.",
                    status.HTTP_403_FORBIDDEN,
                )
            void(product, content, user=user, ip=ip)
        elif content.submitted_version != current.number:
            raise _conflict("nothing_to_withdraw", "This post is not in review.")
        content.submitted_version = None
        content.save(update_fields=["submitted_version", "updated_at"])
        if content.task_id:
            states.post_changed(product, content.task_id, user.full_name)
    return content


def request_changes(user, product_id, content_id, *, ip, version, comment) -> Content:
    with product_write(user, product_id, "content.approve") as product:
        content, current = _load(product, content_id, version)
        void(product, content, user=user, ip=ip)
        content.submitted_version = None
        content.changes_version, content.changes_note = current.number, comment
        content.changes_by_name = user.full_name
        content.save()
        if content.task_id:
            states.post_changed(product, content.task_id, user.full_name)
        audit(
            product,
            content,
            Action.CONTENT_CHANGES_REQUESTED,
            "Requested changes to",
            user=user,
            ip=ip,
            metadata={"version": current.number},
        )
        if content.submitted_by_id:
            _tell(
                product,
                content,
                "Changes were requested on your post",
                user=user,
                users=[content.submitted_by_id],
                key="",
            )
    return content


def approve(user, product_id, content_id, *, ip, version, scheduled_at=None) -> Content:
    """Approve this exact version, without a time or for `scheduled_at`."""
    with product_write(user, product_id, "content.approve") as product:
        content, current = _load(product, content_id, version)
        held = content.approval
        if held and (scheduled_at is None or held.scheduled_at == scheduled_at):
            return content  # already so
        _confirm(product, content, current, scheduled_at, user=user, ip=ip)
    return content


def approve_now(user, product, content_id, *, ip, version) -> None:
    """Publishing now is approving for this moment. The caller holds the product lock and has
    required `content.approve`."""
    content, current = _load(product, content_id, version)
    _confirm(product, content, current, timezone.now(), user=user, ip=ip, now=True)


def schedule(user, product_id, content_id, *, ip, version, scheduled_at) -> Content:
    """A new time for an approved post: a new approval, checked again."""
    with product_write(user, product_id, "content.approve") as product:
        content, current = _load(product, content_id, version)
        if content.approval is None:
            raise _conflict("not_approved", "Approve the post first.")
        if content.approval.scheduled_at != scheduled_at:
            _confirm(product, content, current, scheduled_at, user=user, ip=ip)
    return content


def unschedule(user, product_id, content_id, *, ip, version) -> Content:
    """A change of time: the approval ends with it."""
    with product_write(user, product_id, "content.approve") as product:
        content, _ = _load(product, content_id, version)
        if content.approval is None or content.approval.scheduled_at is None:
            raise _conflict("not_scheduled", "This post is not scheduled.")
        void(product, content, user=user, ip=ip, action=Action.CONTENT_UNSCHEDULED)
    return content


def _check_time(product, content, scheduled_at, now=False) -> None:
    if not now and scheduled_at <= timezone.now():
        raise ValidationError({"scheduled_at": ["Must be in the future."]})
    if content.plan and content.plan.status == PlanStatus.PAUSED:
        raise _conflict("plan_paused", "The plan of this post is paused.")
    task = content.task
    others = Content.objects.filter(task=task).exclude(pk=content.pk)
    if (
        task
        and task.type == TaskType.PUBLISHING
        and others.exclude(approval__scheduled_at=None).exists()
    ):
        raise _conflict("task_has_scheduled_post", "Another post of this task is scheduled.")


def _check_quality(version, moment) -> None:
    """Again, now and under the lock: a fact may have changed since anyone looked. What a model
    has not judged yet is not waited for."""
    issues = checks.run(version, moment=moment)
    blocking = [issue.key for issue in issues if issue.level == checks.BLOCKING]
    if blocking:
        raise _conflict("checks_blocking", "Fix the blocking problems first.", {"keys": blocking})
    seen = set(version.acknowledgements.values_list("key", flat=True))
    unseen = [i.key for i in issues if i.level == checks.WARNING and i.key not in seen]
    if unseen:
        raise _conflict(
            "warnings_unacknowledged", "Acknowledge each warning first.", {"keys": unseen}
        )


def _confirm(product, content, version, scheduled_at, *, user, ip, now=False) -> None:
    publications.check_changeable(content)
    task = content.task
    if task and task.status == TaskStatus.CANCELLED:
        raise _conflict("task_cancelled", "The task of this post was cancelled.")
    if scheduled_at is not None:
        _check_time(product, content, scheduled_at, now)
    channel_id = integrations.channel_id(product)
    if scheduled_at is not None and not integrations.can_schedule(product):
        raise _conflict("channel_not_connected", "Connect a Telegram channel first.")
    # Publishing now is judged by what was found for the time it was to go out.
    moment = factcheck.planned(content) if now or scheduled_at is None else scheduled_at
    _check_quality(version, moment)
    content.approval = Approval.objects.create(
        content=content,
        version=version,
        content_hash=selectors.content_hash(version, channel_id),
        channel=content.channel,
        channel_id=channel_id,
        scheduled_at=scheduled_at,
        approver_id=user.pk,
        approved_by_name=user.full_name,
    )
    content.submitted_version = content.changes_version = None
    content.changes_note = ""
    content.save()
    if scheduled_at is not None:
        publications.plan(content, content.approval)
        if not now:
            factcheck.request(version, scheduled_at, user)
    if task:
        # One time, not two: a publishing task's time is the time of its post.
        if task.type == TaskType.PUBLISHING and scheduled_at is not None:
            Task.objects.filter(pk=task.pk).update(
                scheduled_at=scheduled_at,
                approved_for=scheduled_at,
                approved_by_name=user.full_name,
                version=F("version") + 1,
            )
        states.work_approved(product, task.pk, user.full_name)
    details = {"version": version.number}
    audit(product, content, Action.CONTENT_APPROVED, "Approved", user=user, ip=ip, metadata=details)
    if scheduled_at is not None:
        details = {**details, "scheduled_at": scheduled_at.isoformat()}
        audit(
            product,
            content,
            Action.CONTENT_SCHEDULED,
            "Scheduled",
            user=user,
            ip=ip,
            metadata=details,
        )
    if content.submitted_by_id:
        _tell(
            product,
            content,
            "Your post was approved",
            user=user,
            users=[content.submitted_by_id],
            key=f"content-approved-{content.approval.pk}",
        )


def publishable(content) -> str | None:
    """Why the post may not be sent as it is now; None if its approval still holds. See the
    module's text for what publishing adds. Call under the product lock."""
    content = Content.objects.select_related("approval__version__image", "task", "plan").get(
        pk=content.pk
    )
    approval = content.approval
    if approval is None or approval.scheduled_at is None:
        return "not_scheduled"
    version = approval.version
    if version.number != content.current_version:
        return "version_changed"
    if approval.channel != content.channel or approval.channel_id is None:
        return "channel_changed"
    if approval.content_hash != selectors.content_hash(version, approval.channel_id):
        return "content_changed"
    task = content.task
    if task and task.status == TaskStatus.CANCELLED:
        return "task_cancelled"
    if task and task.type == TaskType.PUBLISHING and task.scheduled_at != approval.scheduled_at:
        return "time_changed"
    if content.plan and content.plan.status == PlanStatus.PAUSED:
        return "plan_paused"
    if any(issue.level == checks.BLOCKING for issue in checks.run(version)):
        return "checks_blocking"
    return None
