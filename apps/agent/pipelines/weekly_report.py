"""The AI part of a weekly report: a summary, insights and recommendations on top of a stored
snapshot, which stays as it is. Everything is written at the end, so a retry doubles nothing."""

from datetime import timedelta

from django.utils import timezone

from apps.agent import lifecycle, pipelines
from apps.ai.models import Job
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.reports import insights
from apps.reports.models import (
    Recommendation,
    RecommendationStatus,
    ReportSummary,
    SummaryStatus,
    WeeklyReport,
)
from apps.usage.models import Operation
from apps.usage.services import ensure_available

NAME = "weekly_report"
REMEMBERED = timedelta(weeks=8)  # how long a refusal counts


def _summary(context) -> ReportSummary:
    return ReportSummary.objects.select_related("report").get(
        report_id=context.run.input["report_id"], product=context.product
    )


def collect(context):
    count = len(insights.figures_of(_summary(context).report.data))
    return pipelines.Outcome(f"{count} figures of the report were collected.")


def write(context):
    row = _summary(context)
    refused = list(
        Recommendation.objects.filter(
            product=context.product,
            status=RecommendationStatus.DISMISSED,
            decided_at__gte=timezone.now() - REMEMBERED,
        ).values_list("action", "text", "grounds")[:30]
    )
    answer = insights.ask(
        context.call(insights.ALIAS, max_output_tokens=insights.OUTPUT),
        row.report.data,
        row.language,
        [(action, text) for action, text, _ in refused],
    )
    found = insights.verify(
        answer, row.report.data, [(action, grounds) for action, _, grounds in refused]
    )

    def apply(product):
        current = _summary(context)
        if current.status == SummaryStatus.READY:
            return "The insights are there already."
        current.summary, current.insights = found["summary"], found["insights"]
        current.status, current.error_code = SummaryStatus.READY, ""
        current.save()
        Recommendation.objects.bulk_create(
            Recommendation(summary=current, product=product, **item)
            for item in found["recommendations"]
        )
        state = lifecycle.state_of(product)
        if found["recommendations"] and state.notify_recommendations:
            notify(
                product.workspace,
                Category.REPORT,
                "New recommendations",
                f"{product.name}: the weekly report has suggestions for you.",
                product=product,
                target_type="weekly_report",
                target_id=str(current.report_id),
                dedupe_key=f"recommendations-{current.pk}",
            )
        return "The insights are ready. Nothing was changed."

    return pipelines.Outcome(apply=apply)


def _prepare(product, input):
    WeeklyReport.objects.get(pk=input["report_id"], product=product)
    ensure_available(product)


def _on_start(run):
    ReportSummary.objects.filter(report_id=run.input["report_id"]).update(
        status=SummaryStatus.RUNNING, error_code="", run_id=run.pk
    )


def _on_finish(run):
    ReportSummary.objects.filter(
        report_id=run.input.get("report_id"), status=SummaryStatus.RUNNING
    ).update(status=SummaryStatus.FAILED, error_code=run.error_code or "cancelled")


pipelines.register(
    pipelines.Pipeline(
        name=NAME,
        usage_operation=Operation.REPORTING,
        stages=(
            pipelines.Stage("collect", "Collecting the figures", collect),
            pipelines.Stage("write", "Preparing insights and recommendations", write),
        ),
        prompt_version=insights.VERSION,
        approval_note="Suggestions only. A person decides what to take.",
        aliases=(insights.ALIAS,),
        job=Job.REPORT,
        title=lambda product, input: "Write the weekly insights",
        prepare=_prepare,
        on_start=_on_start,
        on_finish=_on_finish,
        quiet=True,
    )
)
