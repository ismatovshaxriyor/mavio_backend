"""Reads of the API. A conversation is found only for its owner, within its product."""

from django.db.models import Q
from django.http import Http404

from apps.chat.models import Conversation, Proposal
from apps.content import selectors as content
from apps.intelligence.models import Fact
from apps.reports.models import Goal
from apps.strategy.models import StrategyVersion, WeeklyPlan
from apps.tasks.models import Task
from apps.workspaces.access import get_product_or_404
from apps.workspaces.permissions import has_permission

SEARCH_LIMIT = 10  # of each type


def conversations(user, product, q=""):
    """Someone who may no longer use the chat sees none, their own included."""
    if not has_permission(product.membership.role, "content.edit"):
        return Conversation.objects.none()
    found = Conversation.objects.filter(product=product, owner=user)
    if q:
        matching = found.filter(Q(title__icontains=q) | Q(messages__text__icontains=q))
        found = found.filter(pk__in=matching.values("pk"))
    return found


def conversation(user, product, conversation_id) -> Conversation:
    found = conversations(user, product).filter(pk=conversation_id).first()
    if found is None:
        raise Http404
    return found


def proposal(user, proposal_id) -> Proposal:
    """A card of this person's own conversation, or of a report, in a product they may still
    reach; with the product and the membership as `card.product`."""
    owned = Q(message__conversation__owner=user) | Q(recommendation__isnull=False)
    card = (
        Proposal.objects.select_related("message__conversation")
        .filter(owned, pk=proposal_id)
        .first()
    )
    if card is None:
        raise Http404
    card.product = get_product_or_404(user, card.product_of)
    return card


def _item(kind, obj, label, detail):
    return {"type": kind, "id": obj.pk, "label": label[:200], "detail": detail}


def search(product, q="", kind=None) -> list[dict]:
    """What may be attached to a message, newest first."""

    def strategies():
        found = StrategyVersion.objects.filter(product=product).order_by("-major", "-minor")
        for v in found[:50]:
            yield _item("strategy_version", v, f"Strategy v{v.major}.{v.minor}", v.status)

    def plans():
        for p in WeeklyPlan.objects.filter(product=product).order_by("-week_start")[:50]:
            yield _item("weekly_plan", p, f"Week {p.week_number} plan ({p.week_start})", p.status)

    def tasks():
        found = Task.objects.filter(product=product).order_by("-number")
        if q:
            found = found.filter(title__icontains=q)
        for t in found[:SEARCH_LIMIT]:
            yield _item("task", t, f"TSK-{t.number} {t.title}", t.status)

    def posts():
        found = content.contents(product).order_by("-number")
        if q:
            found = found.filter(title__icontains=q)
        for c in found[:SEARCH_LIMIT]:
            yield _item("content", c, f"CNT-{c.number} {c.title}", c.status)

    def goals():
        for g in Goal.objects.filter(product=product).order_by("-is_primary", "created_at")[:20]:
            yield _item("goal", g, g.kpi_label or g.get_kpi_display(), g.cadence)

    def facts():
        found = Fact.objects.filter(product=product).order_by("-created_at")
        if q:
            found = found.filter(label__icontains=q)
        for f in found[:SEARCH_LIMIT]:
            yield _item("fact", f, f.label, f.status)

    kinds = {
        "strategy_version": strategies,
        "weekly_plan": plans,
        "task": tasks,
        "content": posts,
        "goal": goals,
        "fact": facts,
    }
    results = []
    for name, list_of in kinds.items():
        if kind and name != kind:
            continue
        matching = [item for item in list_of() if q.lower() in item["label"].lower()]
        results += matching[:SEARCH_LIMIT]
    return results
