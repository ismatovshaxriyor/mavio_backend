"""One worker driving one run.

The worker takes a queued run with a token and renews a lease while it lives. Every write checks
the token under the product lock, so a duplicate delivery gets nothing, and a worker whose run
was cancelled or declared lost changes nothing any more. No transaction or lock is open while a
stage runs.
"""

import logging
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.agent import errors, lifecycle, pipelines
from apps.agent.models import AgentRun, RunStage, RunStatus, StageStatus
from apps.ai import client as ai
from apps.products.models import Product, ProductStatus

logger = logging.getLogger(__name__)


class Stopped(Exception):
    """The run is no longer this worker's."""


@dataclass
class Context:
    """What a stage gets."""

    run: AgentRun
    token: uuid.UUID
    pipeline: pipelines.Pipeline
    product: Product
    results: dict  # by stage name, of the completed stages

    def call(self, alias: str, *, max_output_tokens: int) -> ai.Call:
        return ai.Call(
            workspace=self.product.workspace,
            product=self.product,
            alias=alias,
            job=self.pipeline.job,
            operation=self.pipeline.usage_operation,
            run_ref=str(self.run.pk),
            max_output_tokens=max_output_tokens,
        )

    @contextmanager
    def owned(self):
        """A transaction with the locked run, only while it is still this worker's."""
        with _owned(self.run.pk, self.token) as run:
            if run is None:
                raise Stopped
            yield run

    @contextmanager
    def writing(self):
        """The same, for what needs the locked product."""
        with self.owned() as run:
            yield run.product


@contextmanager
def _owned(run_id, token):
    with lifecycle.locked_run(run_id) as run:
        owned = run is not None and run.status == RunStatus.RUNNING and run.lease_token == token
        yield run if owned else None


def _lease_end():
    return timezone.now() + timedelta(seconds=settings.AGENT_LEASE_SECONDS)


def claim(run_id) -> uuid.UUID | None:
    with lifecycle.locked_run(run_id) as run:
        if run is None or run.status != RunStatus.QUEUED:
            return None
        if run.product.status == ProductStatus.ARCHIVED:
            lifecycle.finish(run, RunStatus.CANCELLED, error_code="product_archived")
            return None
        if lifecycle.is_paused(run.product):
            lifecycle.finish(run, RunStatus.CANCELLED, error_code="agent_paused")
            return None
        run.status = RunStatus.RUNNING
        run.lease_token = uuid.uuid4()
        run.lease_expires_at = _lease_end()
        run.started_at = timezone.now()
        lifecycle.emit_run(run)
        run.save()
    return run.lease_token


def _begin_stage(run_id, token) -> tuple[RunStage, Context] | None:
    """Start the next stage that is not done, unless the run has to stop."""
    with _owned(run_id, token) as run:
        if run is None:
            return None
        pipeline = pipelines.find(run.operation)
        stages = list(run.stages.all())
        stage = next((s for s in stages if s.status != StageStatus.COMPLETED), None)
        if stage is None:  # ended with its last stage
            return None
        if lifecycle.is_paused(run.product):
            lifecycle.finish(run, RunStatus.CANCELLED, error_code="agent_paused")
            return None
        if pipeline is None:
            lifecycle.finish(run, RunStatus.FAILED, error_code="internal_error")
            return None
        stage.status = StageStatus.RUNNING
        stage.attempts += 1
        stage.started_at = timezone.now()
        stage.finished_at = None
        stage.error_code, stage.retryable = "", False
        stage.save()
        lifecycle.emit_stage(run, stage)
        run.lease_expires_at = _lease_end()
        run.save()
        results = {s.name: s.result for s in stages if s.status == StageStatus.COMPLETED}
    return stage, Context(run, token, pipeline, run.product, results)


def _complete_stage(context, stage, outcome) -> None:
    with _owned(context.run.pk, context.token) as run:
        if run is None:
            return
        summary = (outcome.apply and outcome.apply(run.product)) or outcome.summary
        stage.status = StageStatus.COMPLETED
        stage.summary = summary[:300]
        stage.result = outcome.result
        stage.flags = outcome.flags
        stage.finished_at = timezone.now()
        lifecycle.attribute_usage(run, stage)
        stage.save()
        run.warnings = run.warnings + outcome.warnings
        lifecycle.emit_stage(run, stage)
        if run.stages.exclude(status=StageStatus.COMPLETED).exists():
            run.save()
        else:
            # With the last write, so that nothing can stop a run whose work is all done.
            lifecycle.finish(run, RunStatus.PARTIAL if run.warnings else RunStatus.COMPLETED)


def _fail(context, stage, error) -> None:
    code, details = errors.classify(error)
    if code == "internal_error":
        # The message can quote a page or an answer, so only the type is logged.
        logger.error("Run %s failed at %s: %s", context.run.pk, stage.name, type(error).__name__)
    with _owned(context.run.pk, context.token) as run:
        if run is None:
            return
        if isinstance(error, errors.StageError):
            run.warnings = run.warnings + error.warnings
        lifecycle.finish(run, RunStatus.FAILED, error_code=code, stage=stage.name, details=details)


@contextmanager
def _heartbeat(run_id, token):
    """Renew the lease while this process lives, however long a stage takes."""
    stop = threading.Event()

    def beat():
        try:
            while not stop.wait(settings.AGENT_LEASE_SECONDS / 3):
                try:
                    AgentRun.objects.filter(pk=run_id, lease_token=token).update(
                        lease_expires_at=_lease_end()
                    )
                except Exception as error:  # the next beat tries again
                    logger.warning("Lease of run %s: %s", run_id, type(error).__name__)
                    connection.close()
        finally:
            connection.close()

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def execute(run_id) -> None:
    token = claim(run_id)
    if token is None:
        return
    with _heartbeat(run_id, token):
        while step := _begin_stage(run_id, token):
            stage, context = step
            definition = next(s for s in context.pipeline.stages if s.name == stage.name)
            try:
                _complete_stage(context, stage, definition.run(context))
            except Stopped:
                return
            except Exception as error:
                _fail(context, stage, error)
