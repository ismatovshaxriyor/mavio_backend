"""Asking for the AI part of a report, and taking or refusing its recommendations."""

import hashlib
import json

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status

from apps.agent import alerts, lifecycle
from apps.agent import services as agent
from apps.agent.models import Trigger
from apps.agent.pipelines.weekly_report import NAME
from apps.chat import proposals
from apps.chat.models import Proposal, ProposalStatus
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.reports import insights
from apps.reports.models import (
    Recommendation,
    RecommendationStatus,
    ReportSummary,
    SummaryStatus,
    WeeklyReport,
)
from apps.workspaces.access import get_product_or_404


def _conflict(code, message):
    return APIError(code, message, status.HTTP_409_CONFLICT)


def state(report) -> dict:
    """{status, reason, run_id, summary, insights, recommendations} of one report version."""
    row = ReportSummary.objects.filter(report=report).first()
    result = {"reason": None, "run_id": None, "summary": "", "insights": []}
    result["recommendations"] = []
    if row is None:
        said = insights.something_to_say(report.data)
        return {"status": "not_made" if said else "nothing_to_say", **result}
    result |= {"run_id": row.run_id, "summary": row.summary, "insights": row.insights}
    result["reason"] = row.error_code or None
    result["recommendations"] = list(
        row.recommendations.select_related("summary__report").prefetch_related("cards")
    )
    return {"status": row.status, **result}


def request(user, product_id, report_id) -> None:
    """Start writing it, once: what is there or being written stays."""
    with product_write(user, product_id, "content.edit") as product:
        report = WeeklyReport.objects.filter(pk=report_id, product=product).first()
        if report is None:
            raise Http404
        row = ReportSummary.objects.filter(report=report).first()
        if row and row.status != SummaryStatus.FAILED:
            return
        if not insights.something_to_say(report.data):
            raise _conflict("nothing_to_report", "Nothing happened in this week to write about.")
        ReportSummary.objects.update_or_create(
            report=report,
            defaults={
                "product": product,
                "status": SummaryStatus.RUNNING,
                "language": user.lang_id or content_language(product.workspace),
            },
        )
        agent.start(
            user, product_id, NAME, input={"report_id": str(report.pk)}, trigger=Trigger.MANUAL
        )


def offer(product, report) -> None:
    """After the tick made a report: only where the product wants it and there is something to
    say. Why it did not start is kept; the report is complete without it. Call under the product
    lock."""
    preferences = lifecycle.state_of(product)
    if not preferences.auto_weekly_report or not insights.something_to_say(report.data):
        return
    row = ReportSummary.objects.create(
        report=report,
        product=product,
        status=SummaryStatus.RUNNING,
        language=content_language(product.workspace, preferences.content_language or None),
    )
    try:
        with transaction.atomic():
            agent.start_scheduled(product.pk, NAME, input={"report_id": str(report.pk)})
    except APIError as error:
        row.status, row.error_code = SummaryStatus.FAILED, error.code
        row.save(update_fields=["status", "error_code", "updated_at"])
        alerts.unattended(product, error.code, target_type="weekly_report", target_id=report.pk)


# Recommendations


def recommendation(user, recommendation_id) -> Recommendation:
    found = (
        Recommendation.objects.select_related("summary__report")
        .prefetch_related("cards")
        .filter(pk=recommendation_id)
        .first()
    )
    if found is None:
        raise Http404
    found.product = get_product_or_404(user, found.product_id)
    return found


def take(user, recommendation_id) -> Proposal:
    """The card of the recommendation, made once. Nothing is changed until it is confirmed."""
    product_id = recommendation(user, recommendation_id).product_id
    with product_write(user, product_id, "content.edit") as product:
        item = recommendation(user, recommendation_id)
        if item.status == RecommendationStatus.DISMISSED:
            raise _conflict("recommendation_dismissed", "This recommendation was dismissed.")
        for card in item.cards.all():
            if card.status == ProposalStatus.CONFIRMED or (
                card.status == ProposalStatus.OPEN and not proposals.is_stale(product, card)
            ):
                return card
        tool, kind, prepare, _ = proposals.PROPOSERS[
            {
                "task": "propose_task",
                "weekly_plan": "propose_weekly_plan",
                "strategy_change": "propose_strategy_change",
            }[item.action]
        ]
        try:
            data, base = prepare(product, tool.parameters(**item.details))
        except (proposals.Refused, ValueError):
            raise _conflict(
                "recommendation_not_applicable",
                "This cannot be prepared as things are now.",
            ) from None
        made = json.dumps([kind, data, base, item.cards.count()], sort_keys=True)
        card = Proposal.objects.create(
            recommendation=item,
            product=product,
            kind=kind,
            data=data,
            base=base,
            fingerprint=hashlib.sha256(made.encode()).hexdigest(),
        )
        item.status = RecommendationStatus.TAKEN
        item.decided_by_name, item.decided_at = user.full_name, timezone.now()
        item.save(update_fields=["status", "decided_by_name", "decided_at", "updated_at"])
    return card


def dismiss(user, recommendation_id) -> None:
    product_id = recommendation(user, recommendation_id).product_id
    with product_write(user, product_id, "content.edit"):
        item = recommendation(user, recommendation_id)
        if item.status == RecommendationStatus.DISMISSED:
            return
        cards = item.cards.all()
        if any(card.status == ProposalStatus.CONFIRMED for card in cards):
            raise _conflict("recommendation_taken", "What it proposed was made already.")
        Proposal.objects.filter(recommendation=item, status=ProposalStatus.OPEN).update(
            status=ProposalStatus.DISMISSED, decided_at=timezone.now()
        )
        item.status = RecommendationStatus.DISMISSED
        item.decided_by_name, item.decided_at = user.full_name, timezone.now()
        item.save(update_fields=["status", "decided_by_name", "decided_at", "updated_at"])
