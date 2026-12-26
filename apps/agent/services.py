"""What people and the beat do with agents and runs."""

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import status

from apps.agent import lifecycle, pipelines
from apps.agent.models import (
    ACTIVE_STATUSES,
    AgentRun,
    AgentState,
    AgentStatus,
    RunStage,
    RunStatus,
    StageStatus,
    Trigger,
)
from apps.ai import router
from apps.ai.errors import AINotConfigured
from apps.audit.models import Action
from apps.audit.services import record
from apps.core import ratelimit
from apps.core.errors import APIError
from apps.products.locking import lock_product, product_write
from apps.products.models import Product
from apps.publishing import schedule as publications

USER_STARTS_PER_HOUR = 20
PRODUCT_STARTS_PER_HOUR = 10
REDISPATCH_AFTER = timedelta(minutes=5)
QUEUE_TIMEOUT = timedelta(hours=1)
# How long the results of a failed or paused run are kept so that it can be retried.
RESULT_RETENTION = timedelta(days=7)


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def create_state(product) -> None:
    AgentState.objects.get_or_create(product=product)


def _audit_state(product, action, summary, *, user, ip):
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=product,
        target_label=product.name,
        summary=summary,
        product=product,
    )


def _active_runs(product):
    runs = list(AgentRun.objects.filter(product=product, status__in=ACTIVE_STATUSES))
    for run in runs:
        run.product = product
    return runs


def stop_runs(product, error_code) -> None:
    """End every run of the product at once. Call under the product lock."""
    for run in _active_runs(product):
        lifecycle.finish(run, RunStatus.CANCELLED, error_code=error_code)


def pause(user, product_id, *, ip) -> None:
    """Queued runs end now; a running one saves its current stage and stops before the next.
    Nothing starts by itself on resume."""
    with product_write(user, product_id, "agent.pause") as product:
        state = lifecycle.state_of(product)
        if state.status == AgentStatus.PAUSED:
            return
        state.status, state.paused_by, state.paused_at = AgentStatus.PAUSED, user, timezone.now()
        state.save()
        for run in _active_runs(product):
            if run.status == RunStatus.QUEUED:
                lifecycle.finish(run, RunStatus.CANCELLED, error_code="agent_paused")
        _audit_state(
            product,
            Action.AGENT_PAUSED,
            f"Paused the agent of {product.name}",
            user=user,
            ip=ip,
        )


def resume(user, product_id, *, ip) -> None:
    with product_write(user, product_id, "agent.pause") as product:
        state = lifecycle.state_of(product)
        if state.status == AgentStatus.ACTIVE:
            return
        publications.mark_missed(product)
        state.status, state.paused_by, state.paused_at = AgentStatus.ACTIVE, None, None
        state.save()
        _audit_state(
            product,
            Action.AGENT_RESUMED,
            f"Resumed the agent of {product.name}",
            user=user,
            ip=ip,
        )


def set_preferences(user, product_id, **fields) -> None:
    with product_write(user, product_id, "product.manage") as product:
        state = lifecycle.state_of(product)
        for name, value in fields.items():
            setattr(state, name, value)
        state.save()


def _check_can_start(product, pipeline):
    if lifecycle.is_paused(product):
        raise _conflict("agent_paused", "The agent of this product is paused.")
    # Said now, not after waiting in the queue.
    needed = [(alias, pipeline.capability) for alias in pipeline.aliases]
    for alias, capability in [*needed, *pipeline.also_needs]:
        if not router.candidates(alias, capability, pipeline.job):
            raise AINotConfigured()


def _limit_starts(user, product, pipeline):
    scope = f"-{pipeline.name}" if pipeline.starts_per_hour else ""
    of_user, of_product = pipeline.starts_per_hour or (
        USER_STARTS_PER_HOUR,
        PRODUCT_STARTS_PER_HOUR,
    )
    ratelimit.hit(f"run-start-user{scope}", str(user.pk), of_user, 60 * 60)
    ratelimit.hit(f"run-start{scope}", str(product.pk), of_product, 60 * 60)


def _check_no_active(product, operation):
    active = AgentRun.objects.filter(
        product=product, operation=operation, status__in=ACTIVE_STATUSES
    ).first()
    if active is not None:
        raise _in_progress(active.pk)


def _in_progress(run_id):
    details = {"run_id": str(run_id)} if run_id else None
    return _conflict("run_in_progress", "This work is running already.", details)


def _save_active(run, **kwargs):
    """The database allows one active run per product and operation."""
    try:
        with transaction.atomic():
            run.save(**kwargs)
    except IntegrityError as error:
        if "agent_one_active_run" not in str(error):
            raise
        raise _in_progress(None) from None


def _dispatch(run):
    from apps.agent.tasks import execute_run

    run_id = str(run.pk)
    # If the broker is down, recover_runs sends it again.
    transaction.on_commit(lambda: execute_run.delay(run_id), robust=True)


def _ref(product, number) -> str:
    words = [w for w in product.name.lower().split() if w[0].isascii() and w[0].isalnum()]
    initials = "".join(word[0] for word in words[:3])
    if len(initials) < 2:
        letters = [c for c in "".join(words) if c.isascii() and c.isalnum()]
        initials = "".join(letters[:2]) or "ag"
    return f"run_{initials}_{number:04d}"


def _next_number(product) -> int:
    create_state(product)
    state = AgentState.objects.filter(product=product)
    # Counted in the database, so that two numbers are never the same.
    state.update(last_run_number=F("last_run_number") + 1, updated_at=timezone.now())
    return state.values_list("last_run_number", flat=True).get()


def start(user, product_id, operation, *, input, trigger) -> AgentRun:
    pipeline = pipelines.find(operation)
    with product_write(user, product_id, "content.edit") as product:
        if not pipeline.concurrent:
            _check_no_active(product, operation)
        pipeline.prepare(product, input)
        _check_can_start(product, pipeline)
        _limit_starts(user, product, pipeline)
        return _create(product, pipeline, input=input, trigger=trigger, user=user)


def start_scheduled(product_id, operation, *, input) -> AgentRun:
    """A run that the clock asks for: the same checks, but for a person's rights and limits."""
    pipeline = pipelines.find(operation)
    with transaction.atomic():
        lock_product(product_id)
        product = Product.objects.select_related("workspace").get(pk=product_id)
        if not pipeline.concurrent:
            _check_no_active(product, operation)
        pipeline.prepare(product, input)
        _check_can_start(product, pipeline)
        return _create(product, pipeline, input=input, trigger=Trigger.SCHEDULED, user=None)


def _create(product, pipeline, *, input, trigger, user) -> AgentRun:
    """Call under the product lock, after the checks."""
    number = _next_number(product)
    now = timezone.now()
    run = AgentRun(
        workspace_id=product.workspace_id,
        product=product,
        operation=pipeline.name,
        title=pipeline.title(product, input)[:200],
        trigger=trigger,
        requested_by=user,
        input=input,
        number=number,
        ref=_ref(product, number),
        prompt_version=pipeline.prompt_version,
        queued_at=now,
        dispatched_at=now,
    )
    _save_active(run, force_insert=True)
    RunStage.objects.bulk_create(
        RunStage(run=run, position=position, name=stage.name, label=stage.label)
        for position, stage in enumerate(pipeline.stages, start=1)
    )
    lifecycle.emit_run(run)
    run.save()
    pipeline.on_start(run)
    _dispatch(run)
    return run


def _run_of(product, run_id) -> AgentRun:
    """The product is the locked one, so the run cannot change under us."""
    run = AgentRun.objects.get(pk=run_id, product=product)
    run.product = product
    return run


def cancel(user, product_id, run_id) -> None:
    """The run ends now. A stage that is waiting for a provider finishes and is paid for, and
    its result is dropped."""
    with product_write(user, product_id, "content.edit") as product:
        run = _run_of(product, run_id)
        if run.status == RunStatus.CANCELLED:
            return
        if run.status not in ACTIVE_STATUSES:
            raise _conflict("run_finished", "This run has already ended.")
        lifecycle.finish(run, RunStatus.CANCELLED)


def retry(user, product_id, run_id) -> None:
    """Continue at the failed stage; completed stages and their results stay."""
    with product_write(user, product_id, "content.edit") as product:
        run = _run_of(product, run_id)
        pipeline = pipelines.find(run.operation)
        if run.status in ACTIVE_STATUSES or not run.retryable or pipeline is None:
            raise _conflict("run_not_retryable", "This run cannot be retried.")
        if not pipeline.concurrent:
            _check_no_active(product, run.operation)
        _check_can_start(product, pipeline)
        pipeline.check_retry(run)
        _limit_starts(user, product, pipeline)
        run.status = RunStatus.QUEUED
        run.requested_by = user
        run.queued_at = run.dispatched_at = timezone.now()
        run.started_at = run.finished_at = None
        run.error_code, run.error_stage, run.error_details = "", "", None
        run.retryable = False
        # The stages that are done keep their warnings; the others report theirs again.
        done = run.stages.filter(status=StageStatus.COMPLETED).exists()
        run.warnings = run.warnings if done else []
        _save_active(run)
        for stage in run.stages.exclude(status=StageStatus.COMPLETED):
            stage.status = StageStatus.PENDING
            stage.error_code, stage.retryable = "", False
            stage.started_at = stage.finished_at = None
            stage.save()
            lifecycle.emit_stage(run, stage)
        lifecycle.emit_run(run)
        run.save()
        pipeline.on_start(run)
        _dispatch(run)


def recover_runs() -> None:
    """End runs whose worker died, resend lost messages, and drop old results.

    A lost run is failed, not resumed: resuming would repeat a paid request without anyone
    asking, for ever if the request itself is what kills the worker.
    """
    now = timezone.now()
    lost = Q(status=RunStatus.RUNNING, lease_expires_at__lt=now)
    stale = Q(status=RunStatus.QUEUED, dispatched_at__lt=now - REDISPATCH_AFTER)
    for run_id in AgentRun.objects.filter(lost | stale).values_list("pk", flat=True):
        with lifecycle.locked_run(run_id) as run:
            if run is None:
                continue
            if run.status == RunStatus.RUNNING and run.lease_expires_at < now:
                _lose(run, now)
            elif run.status == RunStatus.QUEUED and run.queued_at < now - QUEUE_TIMEOUT:
                lifecycle.finish(run, RunStatus.FAILED, error_code="not_started")
            elif run.status == RunStatus.QUEUED and run.dispatched_at < now - REDISPATCH_AFTER:
                run.dispatched_at = now
                run.save(update_fields=["dispatched_at", "updated_at"])
                _dispatch(run)
    _drop_old_results(now)


def _lose(run, now):
    # A heartbeat may have arrived since the run was read; the row lock makes it wait.
    if not AgentRun.objects.select_for_update().filter(pk=run.pk, lease_expires_at__lt=now):
        return
    stage = run.stages.filter(status=StageStatus.RUNNING).first()
    lifecycle.finish(
        run, RunStatus.FAILED, error_code="worker_lost", stage=stage.name if stage else ""
    )


def _drop_old_results(now):
    old = AgentRun.objects.filter(
        status__in=(RunStatus.FAILED, RunStatus.CANCELLED),
        finished_at__lt=now - RESULT_RETENTION,
    )
    for run_id in old.filter(retryable=True).values_list("pk", flat=True):
        with lifecycle.locked_run(run_id) as run:
            if run is not None and run.status not in ACTIVE_STATUSES:
                run.retryable = False
                run.save(update_fields=["retryable", "updated_at"])
                run.stages.update(result=None)
