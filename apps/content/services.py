"""Every write of a post by a person. Each makes a new version; none is changed."""

import hashlib

from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.agent import services as agent
from apps.agent.models import ACTIVE_STATUSES, Trigger
from apps.content import checks, drafts, factcheck, images, selectors, telegram, voiding
from apps.content.models import (
    Acknowledgement,
    Content,
    ContentBrief,
    ContentImage,
    ContentSuggestion,
    ContentVersion,
    PostType,
    SuggestionStatus,
    VersionSource,
    Writer,
)
from apps.core import files
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.strategy.models import APPROVED_PLANS, WeeklyPlan
from apps.tasks import services as tasks
from apps.tasks import states
from apps.tasks.models import CLOSED, Task, TaskType
from apps.tracking import links as tracked

MAX_CONTENT = 2000
MAX_VERSIONS = 500
CONTENT_TASKS = (TaskType.CONTENT_CREATION, TaskType.CONTENT_REVIEW, TaskType.PUBLISHING)


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def _get(product, content_id) -> Content:
    content = (
        Content.objects.select_related("approval__version", "task")
        .filter(pk=content_id, product=product)
        .first()
    )
    if content is not None:
        content.product = product
    if content is None:
        raise Http404
    return content


def _current(content, expected=None) -> ContentVersion:
    if expected is not None and content.current_version != expected:
        raise _conflict(
            "version_conflict",
            "The post was changed meanwhile. Load it again.",
            {"current_version": content.current_version},
        )
    return content.versions.select_related("image").get(number=content.current_version)


def _canonical(body) -> str:
    try:
        return telegram.canonical(body)
    except telegram.FormattingError as error:
        raise ValidationError({"body": [str(error)]}) from None


def _links(product, *, task_id=None, plan_id=None) -> dict:
    """The task and the plan a post belongs to, both of this product."""
    task = plan = None
    if task_id:
        task = Task.objects.filter(pk=task_id, product=product).first()
        if task is None or task.type not in CONTENT_TASKS or task.status in CLOSED:
            raise ValidationError({"task_id": ["Not an open content task of this product."]})
        plan = task.plan
    if plan_id:
        chosen = WeeklyPlan.objects.filter(
            pk=plan_id, product=product, status__in=APPROVED_PLANS
        ).first()
        if chosen is None or (plan and plan != chosen):
            raise ValidationError({"plan_id": ["Not the approved plan this belongs to."]})
        plan = chosen
    return {"task": task, "plan": plan}


def _check_room(product):
    if Content.objects.filter(product=product).count() >= MAX_CONTENT:
        raise _conflict("content_limit_reached", "This product has too many posts.")


def create(
    user, product_id, *, title, body="", task_id=None, plan_id=None, proposal_id=None, **fields
) -> Content:
    with product_write(user, product_id, "content.edit") as product:
        _check_room(product)
        links = _links(product, task_id=task_id, plan_id=plan_id)
        return drafts.create(
            product,
            title=title,
            body=_canonical(body),
            language=content_language(product.workspace),
            author=Writer.PERSON,
            created_by_name=user.full_name,
            source=VersionSource.MANUAL,
            proposal_id=proposal_id,
            **links,
            **fields,
        )


def _add(content, previous, *, user, source, **changes) -> ContentVersion:
    if content.current_version >= MAX_VERSIONS:
        raise _conflict("version_limit_reached", "This post has too many versions.")
    product = content.product
    # Recorded as what it is: the post leaves the schedule in this transaction.
    voiding.void(product, content, user=user)
    version = drafts.add(
        content,
        previous,
        author=Writer.PERSON,
        created_by_name=user.full_name,
        source=source,
        **changes,
    )
    if task := content.task:
        if task.type == TaskType.PUBLISHING:
            states.settle(product)
        else:
            states.post_changed(product, task.pk, user.full_name)
    return version


def edit(
    user,
    product_id,
    content_id,
    *,
    version,
    title=None,
    body=None,
    remove_image=False,
    proposal_id=None,
    **labels,
) -> Content:
    """A new version if the title, the text or the image changes."""
    with product_write(user, product_id, "content.edit") as product:
        content = _get(product, content_id)
        previous = _current(content, version)
        changes = {}
        if title is not None and title != previous.title:
            changes["title"] = title
        if body is not None and (body := _canonical(body)) != previous.body:
            # The notes spoke of the old text.
            changes |= {"body": body, "notes": []}
        if remove_image and previous.image_id:
            changes["image"] = None
        if labels:
            for name, value in labels.items():
                setattr(content, name, value)
            content.save(update_fields=[*labels, "updated_at"])
        if changes:
            _add(
                content,
                previous,
                user=user,
                source=VersionSource.EDIT,
                proposal_id=proposal_id,
                **changes,
            )
    return content


def _store_image(content, data, suffix, **fields) -> ContentImage:
    return ContentImage.objects.create(
        content=content,
        file=files.save("content", suffix, data),
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        **fields,
    )


@files.discard_on_rollback()
def set_image(user, product_id, content_id, *, version, upload) -> Content:
    picture = images.read(upload)
    with product_write(user, product_id, "content.edit") as product:
        content = _get(product, content_id)
        previous = _current(content, version)
        image = _store_image(
            content,
            picture.data,
            picture.suffix,
            content_type=picture.content_type,
            width=picture.width,
            height=picture.height,
        )
        _add(content, previous, user=user, source=VersionSource.IMAGE, image=image)
    return content


def restore(user, product_id, content_id, *, version, from_version) -> Content:
    """An earlier version again, as a new one. What was decided about it is not revived."""
    with product_write(user, product_id, "content.edit") as product:
        content = _get(product, content_id)
        previous = _current(content, version)
        old = content.versions.filter(number=from_version).first()
        if old is None:
            raise Http404
        _add(
            content,
            previous,
            user=user,
            source=VersionSource.RESTORE,
            based_on=old.number,
            title=old.title,
            body=old.body,
            image=old.image,
            notes=old.notes,
        )
    return content


def track_links(user, product_id, content_id, *, version) -> Content:
    """The links to the product's site as tracked ones: a new version, to be approved like
    any other. Nothing changes if there is nothing to track."""
    with product_write(user, product_id, "content.edit") as product:
        content = _get(product, content_id)
        previous = _current(content, version)
        body = tracked.apply(product, previous.body, content=content, name=user.full_name)
        if body != previous.body:
            _add(content, previous, user=user, source=VersionSource.LINKS, body=body)
    return content


@files.discard_on_rollback()
def duplicate(user, product_id, content_id) -> Content:
    """A new post with the same text and a copy of the image, without task, plan or decisions."""
    with product_write(user, product_id, "content.edit") as product:
        _check_room(product)
        original = _get(product, content_id)
        source = _current(original)
        content = drafts.create(
            product,
            title=source.title,
            body=source.body,
            language=source.language,
            author=Writer.PERSON,
            created_by_name=user.full_name,
            source=VersionSource.DUPLICATE,
            notes=source.notes,
            pillar=original.pillar,
            post_type=original.post_type,
        )
        if old := source.image:
            with files.storage().open(old.file) as stored:
                data = stored.read()
            image = _store_image(
                content,
                data,
                "." + old.file.rpartition(".")[2],
                content_type=old.content_type,
                width=old.width,
                height=old.height,
                generated=old.generated,
                run_id=old.run_id,
            )
            _add(
                content,
                _current(content),
                user=user,
                source=VersionSource.DUPLICATE,
                image=image,
            )
    return content


def acknowledge(user, product_id, content_id, *, number, key, scheduled_at=None) -> ContentVersion:
    """Say that a warning was seen. It holds for this version and these words only."""
    with product_write(user, product_id, "content.approve") as product:
        content = _get(product, content_id)
        version = selectors.version(content, number)
        moment = scheduled_at or factcheck.planned(content)
        found = checks.run(version, moment=moment)
        issue = next((issue for issue in found if issue.key == key), None)
        if issue is None:
            raise _conflict("check_not_found", "That warning is not there (any more).")
        if issue.level == checks.BLOCKING:
            raise _conflict("check_blocking", "This has to be fixed; it cannot be acknowledged.")
        Acknowledgement.objects.get_or_create(
            version=version, key=key, defaults={"by_name": user.full_name}
        )
    return selectors.version(content, number)


# What Mavio is asked for


def generate(user, product_id, config):
    """Start the generation of a new post."""
    with product_write(user, product_id, "content.edit") as product:
        _check_room(product)
        config = dict(config)
        links = _links(product, task_id=config.get("task_id"), plan_id=config.get("plan_id"))
        config["task_id"] = str(links["task"].pk) if links["task"] else None
        config["plan_id"] = str(links["plan"].pk) if links["plan"] else None
        config["language"] = content_language(product.workspace, config.get("language"))
        config.setdefault("post_type", PostType.CUSTOM)
        brief = ContentBrief.objects.create(
            product=product, config=config, requested_by_name=user.full_name
        )
        run = agent.start(
            user,
            product_id,
            selectors.GENERATE,
            input={"brief_id": str(brief.pk)},
            trigger=Trigger.MANUAL,
        )
        ContentBrief.objects.filter(pk=brief.pk).update(run_id=run.pk)
        if links["task"]:
            states.mavio_started(links["task"])
    return run


def start_task(user, product_id, task_id, *, version) -> Task:
    with product_write(user, product_id, "content.edit") as product:
        task = Task.objects.filter(pk=task_id, product=product).first()
        if task and states.is_mavios_writing(task):
            return execute_task(user, product_id, task_id, version=version)
        return tasks.start(user, product_id, task_id, version=version)


def cancel_task(user, product_id, task_id, *, ip, version, scope) -> Task:
    """Stopping a task also stops the run that writes for it."""
    with product_write(user, product_id, "content.edit") as product:
        task = tasks.cancel(user, product_id, task_id, ip=ip, version=version, scope=scope)
        run = selectors.task_run(product, task.pk)
        if run and run.status in ACTIVE_STATUSES:
            agent.cancel(user, product_id, run.pk)
    return Task.objects.select_related("plan").get(pk=task.pk)


def execute_task(user, product_id, task_id, *, version):
    """Start a writing task of Mavio: the run that writes its post."""
    with product_write(user, product_id, "content.edit"):
        task = tasks.start(user, product_id, task_id, version=version)
        config = dict.fromkeys(("topic", "objective", "instructions"), "")
        config |= {"task_id": task.pk, "pillar": task.pillar, "post_type": PostType.CUSTOM}
        generate(user, product_id, config)
    return Task.objects.select_related("plan").get(pk=task.pk)


def request_revision(user, product_id, content_id, *, version, instructions):
    with product_write(user, product_id, "content.edit") as product:
        content = _get(product, content_id)
        current = _current(content, version)
        if not telegram.read(current.body).text:
            raise _conflict("content_empty", "There is no text to revise yet.")
        suggestion = ContentSuggestion.objects.create(
            content=content, base_version=current.number, instructions=instructions
        )
        run = agent.start(
            user,
            product_id,
            selectors.REVISE,
            input={"suggestion_id": str(suggestion.pk)},
            trigger=Trigger.MANUAL,
        )
        ContentSuggestion.objects.filter(pk=suggestion.pk).update(run_id=run.pk)
    return suggestion


def _suggestion(content, suggestion_id) -> ContentSuggestion:
    suggestion = content.suggestions.filter(pk=suggestion_id).first()
    if suggestion is None:
        raise Http404
    return suggestion


def accept_suggestion(user, product_id, content_id, suggestion_id, *, version) -> Content:
    """The proposed text becomes a new version, if the post is still what it was written for."""
    with product_write(user, product_id, "content.edit") as product:
        content = _get(product, content_id)
        suggestion = _suggestion(content, suggestion_id)
        if suggestion.status != SuggestionStatus.READY:
            raise _conflict("suggestion_not_ready", "There is no proposal to accept.")
        previous = _current(content, version)
        if suggestion.base_version != previous.number:
            raise _conflict(
                "suggestion_outdated", "The post was changed after this was asked for. Ask again."
            )
        accepted = _add(
            content,
            previous,
            user=user,
            source=VersionSource.REVISION,
            title=suggestion.title or previous.title,
            body=suggestion.body,
            notes=suggestion.notes,
        )
        factcheck.request(accepted, factcheck.planned(content), user)
        suggestion.status = SuggestionStatus.ACCEPTED
        suggestion.save(update_fields=["status", "updated_at"])
    return content


def discard_suggestion(user, product_id, content_id, suggestion_id) -> ContentSuggestion:
    with product_write(user, product_id, "content.edit") as product:
        suggestion = _suggestion(_get(product, content_id), suggestion_id)
        if suggestion.status == SuggestionStatus.ACCEPTED:
            raise _conflict("suggestion_not_ready", "This proposal was accepted already.")
        suggestion.status = SuggestionStatus.DISCARDED
        suggestion.save(update_fields=["status", "updated_at"])
    return suggestion


def stored_files(product) -> list[str]:
    return list(
        ContentImage.objects.filter(content__product=product).values_list("file", flat=True)
    )
