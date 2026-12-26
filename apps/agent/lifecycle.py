"""The transitions of a run, shared by requests, the worker and the sweeper.

Every write of a run happens inside a transaction that holds the product's row lock. That one
lock serialises workers, requests, pause, archive and deletion, and keeps event numbers gapless.
"""

from contextlib import contextmanager

from django.db import transaction
from django.db.models import Sum
from django.http import Http404
from django.utils import timezone

from apps.agent import alerts, errors, pipelines
from apps.agent.models import (
    AgentRun,
    AgentState,
    AgentStatus,
    RunEvent,
    RunStatus,
    StageStatus,
    Trigger,
)
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.products.locking import lock_product
from apps.usage.models import UsageRecord
from apps.usage.services import announce_refusal

USAGE_FIELDS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "cost",
)


def state_of(product) -> AgentState:
    """The stored state, or the default one. Call under the product lock before saving it."""
    return AgentState.objects.filter(product=product).first() or AgentState(product=product)


def is_paused(product) -> bool:
    return AgentState.objects.filter(product=product, status=AgentStatus.PAUSED).exists()


@contextmanager
def locked_run(run_id):
    """The run, read under its product's lock; None when it or the product is gone."""
    product_id = AgentRun.objects.filter(pk=run_id).values_list("product_id", flat=True).first()
    with transaction.atomic():
        run = product = None
        if product_id is not None:
            try:
                product = lock_product(product_id, allow_archived=True)
            except Http404:
                pass
        if product is not None:
            run = AgentRun.objects.filter(pk=run_id).first()
        if run is not None:
            run.product = product
        yield run


def emit(run, type, data) -> None:
    """Add an event; the caller saves the run afterwards."""
    run.last_sequence += 1
    RunEvent.objects.create(run=run, sequence=run.last_sequence, type=type, data=data)


def error_of(code, stage="") -> dict | None:
    if not code:
        return None
    return {
        "code": code,
        "message": errors.message(code),
        "retryable": errors.retryable(code),
        "stage": stage or None,
    }


def emit_run(run) -> None:
    error = error_of(run.error_code, run.error_stage)
    if error:
        error["retryable"] = run.retryable
    emit(run, "run", {"status": run.status, "error": error})


def emit_stage(run, stage) -> None:
    emit(
        run,
        "stage",
        {
            "name": stage.name,
            "position": stage.position,
            "status": stage.status,
            "summary": stage.summary,
            "error_code": stage.error_code or None,
        },
    )


def attribute_usage(run, stage) -> None:
    """Give the stage what was recorded for the run and no other stage has yet."""
    records = UsageRecord.objects.filter(run_ref=str(run.pk), workspace_id=run.workspace_id)
    total = records.aggregate(**{name: Sum(name, default=0) for name in USAGE_FIELDS})
    others = run.stages.exclude(pk=stage.pk).aggregate(
        **{name: Sum(name, default=0) for name in USAGE_FIELDS}
    )
    for name in USAGE_FIELDS:
        setattr(stage, name, total[name] - others[name])


def finish(run, status, *, error_code="", stage="", details=None) -> None:
    """End a run. Call with the run from `locked_run`, or one read under the product lock."""
    now = timezone.now()
    run.status = status
    run.finished_at = now
    run.lease_token = run.lease_expires_at = None
    run.error_code, run.error_stage, run.error_details = error_code, stage, details
    # A cancelled run stays cancelled: only a pause leaves something to continue.
    run.retryable = bool(error_code) and errors.retryable(error_code)
    done = status in (RunStatus.COMPLETED, RunStatus.PARTIAL)
    for item in run.stages.all():
        if item.status == StageStatus.RUNNING:
            item.status = StageStatus.FAILED if status == RunStatus.FAILED else StageStatus.SKIPPED
            item.finished_at = now
            if status == RunStatus.FAILED:
                item.error_code, item.retryable = error_code, run.retryable
            attribute_usage(run, item)
        elif item.status == StageStatus.PENDING and not done:
            item.status = StageStatus.SKIPPED
        else:
            continue
        item.save()
        emit_stage(run, item)
    if not run.retryable:
        # Nothing will read the intermediate results again.
        run.stages.update(result=None)
    emit_run(run)
    run.save()
    if pipeline := pipelines.find(run.operation):
        pipeline.on_finish(run)
    _tell(run, pipeline)


def _tell(run, pipeline) -> None:
    """Cancelled runs were stopped by a person, who knows."""
    titles = {
        RunStatus.COMPLETED: (Category.REPORT, "Finished"),
        RunStatus.PARTIAL: (Category.REPORT, "Finished with gaps"),
        RunStatus.FAILED: (Category.AGENT_FAILURE, "Failed"),
    }
    if run.status not in titles:
        return
    workspace = run.product.workspace
    if run.error_code == "ai_budget_exceeded":
        announce_refusal(workspace, run.product, run.error_details["scope"])
    if run.requested_by_id is None:
        if run.trigger == Trigger.SCHEDULED and run.status == RunStatus.FAILED:
            alerts.unattended(run.product, run.error_code, target_type="run", target_id=run.pk)
        return
    if pipeline and pipeline.quiet:
        return
    category, word = titles[run.status]
    reason = f" {errors.message(run.error_code)}" if run.error_code else ""
    notify(
        workspace,
        category,
        f"{word}: {run.title}",
        f"Run {run.ref} of {run.product.name}.{reason}",
        product=run.product,
        users=[run.requested_by_id],
        target_type="run",
        target_id=run.pk,
    )
