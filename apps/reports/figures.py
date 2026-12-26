"""The reports, computed by code from what is stored. Everything returned is plain JSON data,
so that a weekly snapshot keeps exactly what was shown.

What is unknown has no value, never 0. A range before the product existed, or before its links
could be counted, is unknown; a range that only partly reaches back says so.
"""

from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, F, Min, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.audit.models import Action, AuditEvent
from apps.content import telegram
from apps.content.models import Content
from apps.core.metrics import measured, not_configured, unavailable
from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Sent
from apps.reports.definitions import LEDGER, PERSON, TASKS, TRACKER, UNSUPPORTED
from apps.reports.periods import Period, before, chosen
from apps.tasks import times
from apps.tasks.models import AssigneeType, Task, TaskDependency, TaskEvent, TaskStatus
from apps.tracking import links
from apps.tracking.models import ClickDaily, TrackedLink, Tracking

_OUT = (Sent.PUBLISHED, Sent.UNCERTAIN)
APPROVAL_WAIT = timedelta(hours=24)  # longer than this is a bottleneck
MAX_LISTED = 50
MAX_POSTS = 100


def local_day(product, moment):
    return moment.astimezone(ZoneInfo(product.timezone)).date()


def _iso(value):
    return value.isoformat() if value else None


# Since when clicks are counted


def click_basis(products) -> dict:
    """By product id: the day from which clicks are counted, or the metric that says why none
    are. A few queries however many products."""
    base = links.configured()
    out = Publication.objects.filter(product__in=products, status__in=_OUT)
    if base:
        rows = out.filter(version__body__contains=base + links.PATH)
        rows = rows.values("product_id").annotate(
            since=Min(Coalesce("published_at", "scheduled_at"))
        )
        first = {row["product_id"]: row["since"] for row in rows}
    else:  # no domain any more: what was counted stays
        rows = ClickDaily.objects.filter(product__in=products, click__gt=0)
        rows = rows.values("product_id").annotate(since=Min("day"))
        first = {row["product_id"]: row["since"] for row in rows}
    enabled = set(
        Tracking.objects.filter(product__in=products, enabled=True).values_list(
            "product_id", flat=True
        )
    )
    result = {}
    for product in products:
        since = first.get(product.pk)
        if since is not None:
            result[product.pk] = local_day(product, since) if base else since
        elif not base:
            result[product.pk] = not_configured("no_tracking_domain")
        elif product.pk not in enabled:
            result[product.pk] = not_configured("tracking_off")
        else:
            result[product.pk] = unavailable("no_published_link", TRACKER)
    return result


def clicks_metric(basis, count: int, span: Period) -> dict:
    if isinstance(basis, dict):
        return basis
    if span.last < basis:
        return unavailable("before_tracking", TRACKER)
    metric = measured(count, TRACKER)
    if span.first < basis:
        metric["reason"] = "partly_before_tracking"
    return metric


def _known(product, span, metric) -> dict:
    """Nothing is known of days before the product existed."""
    born = local_day(product, product.created_at)
    if span.last < born:
        return unavailable("before_product", metric["source"])
    if span.first < born and metric["status"] in ("measured", "manual") and not metric["reason"]:
        metric = {**metric, "reason": "partly_before_product"}
    return metric


def _share(part: int, whole: int, source: str, empty: str) -> dict:
    if not whole:
        return unavailable(empty, source)
    return measured(round(part * 100 / whole, 1), source)


# The counts of one range


def _falls_in(span: Period) -> Q:
    """See `definitions`: by time, else deadline, else the week of the plan."""
    timed = Q(scheduled_at__gte=span.start, scheduled_at__lt=span.end)
    due = Q(scheduled_at=None, deadline_at__gte=span.start, deadline_at__lt=span.end)
    week = Q(
        scheduled_at=None,
        deadline_at=None,
        plan__week_start__gte=span.first,
        plan__week_start__lte=span.last,
    )
    return timed | due | week


def planned_tasks(product, span: Period):
    return Task.objects.filter(_falls_in(span), product=product).exclude(
        status=TaskStatus.CANCELLED
    )


def _clicks(product, span):
    rows = ClickDaily.objects.filter(product=product, day__range=(span.first, span.last))
    return rows.aggregate(total=Sum("click"))["total"] or 0


def _publication_counts(product, span) -> dict:
    by_telegram = Q(status=Sent.PUBLISHED, message_id__isnull=False)
    sent = Q(published_at__gte=span.start, published_at__lt=span.end)
    due = Q(scheduled_at__gte=span.start, scheduled_at__lt=span.end)
    return Publication.objects.filter(product=product).aggregate(
        confirmed=Count("pk", filter=by_telegram & sent),
        by_person=Count("pk", filter=Q(status=Sent.PUBLISHED, message_id=None) & sent),
        confirmed_of_due=Count("pk", filter=by_telegram & due),
        failed=Count("pk", filter=Q(status=Sent.FAILED) & due),
        uncertain=Count("pk", filter=Q(status=Sent.UNCERTAIN) & due),
        blocked=Count("pk", filter=Q(status=Sent.BLOCKED) & due),
    )


def _task_counts(product, span) -> dict:
    return planned_tasks(product, span).aggregate(
        planned=Count("pk"), completed=Count("pk", filter=Q(status=TaskStatus.COMPLETED))
    )


def _metrics(product, span, basis) -> dict:
    sent = _publication_counts(product, span)
    tasks = _task_counts(product, span)
    resolved = sent["confirmed_of_due"] + sent["failed"]
    person = {"value": sent["by_person"], "status": "manual", "source": PERSON, "reason": None}
    metrics = {
        "published_posts": measured(sent["confirmed"], LEDGER),
        "published_by_person": person,
        "planned_tasks": measured(tasks["planned"], TASKS),
        "completed_tasks": measured(tasks["completed"], TASKS),
        "completion_rate": _share(tasks["completed"], tasks["planned"], TASKS, "no_planned_tasks"),
        "publishing_success_rate": _share(
            sent["confirmed_of_due"], resolved, LEDGER, "no_resolved_publications"
        ),
    }
    metrics = {name: _known(product, span, metric) for name, metric in metrics.items()}
    count = 0 if isinstance(basis, dict) else _clicks(product, span)
    metrics["tracked_clicks"] = _known(product, span, clicks_metric(basis, count, span))
    for name in UNSUPPORTED:
        metrics[name] = unavailable("not_supported")
    return metrics


def compare(current: dict, previous: dict) -> dict:
    """The change against the range before, only where both are wholly known and the base is
    not 0."""
    unknown = {"status": "comparison_unavailable", "absolute": None, "percent": None}
    if current["value"] is None:
        return {**unknown, "reason": "current_unknown"}
    if previous["value"] is None:
        return {**unknown, "reason": "base_unknown"}
    if current["reason"] or previous["reason"]:
        return {**unknown, "reason": "partly_known"}
    if not previous["value"]:
        return {**unknown, "reason": "base_is_zero"}
    change = current["value"] - previous["value"]
    return {
        "status": "available",
        "absolute": round(change, 1),
        "percent": round(change * 100 / previous["value"], 1),
        "reason": None,
    }


def _clicks_by_day(product, span, basis) -> list:
    if isinstance(basis, dict):
        return []
    rows = ClickDaily.objects.filter(product=product, day__range=(span.first, span.last))
    counted = dict(rows.values_list("day").annotate(total=Sum("click")))
    born = local_day(product, product.created_at)
    days = (span.first + timedelta(days=n) for n in range(span.days))
    return [
        {
            "day": day.isoformat(),
            # Unknown before counting began; 0 is a day without a click.
            "clicks": counted.get(day, 0) if day >= max(basis, born) else None,
        }
        for day in days
    ]


def overview(product, span: Period, *, compared: bool) -> dict:
    basis = click_basis([product])[product.pk]
    metrics = _metrics(product, span, basis)
    previous_span = before(product, span) if compared else None
    previous = _metrics(product, previous_span, basis) if compared else None
    rows = []
    for name, metric in metrics.items():
        row = {"key": name, "current": metric, "previous": None, "comparison": None}
        if compared:
            row |= {"previous": previous[name], "comparison": compare(metric, previous[name])}
        rows.append(row)
    return {
        "period": span.as_data(),
        "previous_period": previous_span.as_data() if compared else None,
        "time_zone": product.timezone,
        "tracking_since": None if isinstance(basis, dict) else basis.isoformat(),
        "metrics": rows,
        "clicks_by_day": _clicks_by_day(product, span, basis),
    }


# Content


def content(product, span: Period) -> dict:
    """The posts sent in the range with the clicks, of the range, on the links each holds."""
    basis = click_basis([product])[product.pk]
    found = list(
        Publication.objects.filter(
            product=product,
            status=Sent.PUBLISHED,
            published_at__gte=span.start,
            published_at__lt=span.end,
        )
        .select_related("content", "version")
        .order_by("-published_at", "pk")[: MAX_POSTS + 1]
    )
    more, found = len(found) > MAX_POSTS, found[:MAX_POSTS]
    held = {
        item.pk: {
            slug for url in telegram.read(item.version.body).links if (slug := links.slug_of(url))
        }
        for item in found
    }
    slugs = set().union(*held.values()) if held else set()
    link_ids = dict(
        TrackedLink.objects.filter(product=product, slug__in=slugs).values_list("slug", "pk")
    )
    daily = {}
    rows = ClickDaily.objects.filter(
        link_id__in=link_ids.values(), day__range=(span.first, span.last)
    )
    for link_id, day, clicks in rows.values_list("link_id", "day", "click"):
        daily.setdefault(link_id, Counter())[day] += clicks
    posts = []
    for item in found:
        ids = [link_ids[slug] for slug in held[item.pk] if slug in link_ids]
        per_day = sum((daily.get(link_id, Counter()) for link_id in ids), Counter())
        if ids:
            sent_on = local_day(product, item.published_at)
            own = basis if not isinstance(basis, dict) else sent_on
            clicks = clicks_metric(own, sum(per_day.values()), span)
            # Its own links: days before the post was out are not missing from its count.
            clicks = {**clicks, "reason": None} if sent_on >= span.first else clicks
        else:
            clicks = unavailable("no_tracked_link")
        posts.append(
            {
                "content_id": str(item.content_id),
                "number": f"CNT-{item.content.number}",
                "title": item.version.title,
                "pillar": item.content.pillar,
                "post_type": item.content.post_type,
                "published_at": _iso(item.published_at),
                "confirmed_by": "telegram" if item.message_id else "person",
                "url": item.url or None,
                "tracked": bool(ids),
                "clicks": clicks,
                "clicks_by_day": [
                    {"day": day.isoformat(), "clicks": per_day[day]} for day in sorted(per_day)
                ],
            }
        )
    posts.sort(key=lambda post: (post["clicks"]["value"] is None, -(post["clicks"]["value"] or 0)))
    count = 0 if isinstance(basis, dict) else _clicks(product, span)
    tracked = sum(post["tracked"] for post in posts)
    return {
        "period": span.as_data(),
        "time_zone": product.timezone,
        "tracked_clicks": _known(product, span, clicks_metric(basis, count, span)),
        "posts_with_tracked_links": tracked,
        "posts_without_tracked_links": len(posts) - tracked,
        "posts": posts,
        "more_posts": more,
    }


# Execution

RULES = {
    "approval_waiting": "Sent for review more than 24 hours ago and not approved.",
    "task_blocked": "A task that waits for tasks that are not completed.",
    "task_late": "A task past its time or deadline and not completed.",
    "task_failed": "A task whose last attempt failed.",
    "publication_problem": "A sending that failed, is uncertain or was held back.",
}


def _waiting(**which):
    """Posts whose current version waits for an approval."""
    return Content.objects.filter(approval=None, submitted_version=F("current_version"), **which)


def _late(now, **which):
    """Past their time or deadline and not done."""
    past = Q(scheduled_at__lt=now) | Q(scheduled_at=None, deadline_at__lt=now)
    return Task.objects.filter(past, **which).exclude(
        status__in=(TaskStatus.COMPLETED, TaskStatus.CANCELLED)
    )


def _issue(kind, key, label, since, reason) -> dict:
    return {
        "kind": kind,
        "id": str(key),
        "label": label[:200],
        "since": _iso(since),
        "reason": reason,
    }


def _bottlenecks(product, now) -> list:
    """As things are now, each by one of `RULES`; reasons are only what is stored."""
    found = []
    waiting = list(_waiting(product=product).values_list("pk", "number")[:MAX_LISTED])
    submitted = {}
    if waiting:
        rows = AuditEvent.objects.filter(
            workspace_id=product.workspace_id,
            action=Action.CONTENT_SUBMITTED,
            target_id__in=[str(pk) for pk, _ in waiting],
        ).values_list("target_id", "created_at")
        for target, at in rows:
            submitted[target] = max(at, submitted.get(target, at))
    for key, number in waiting:
        at = submitted.get(str(key))
        if at and now - at > APPROVAL_WAIT:
            found.append(_issue("approval_waiting", key, f"CNT-{number}", at, None))

    tasks = list(
        Task.objects.filter(
            product=product, status__in=(TaskStatus.BLOCKED, TaskStatus.FAILED)
        ).order_by("number")[:MAX_LISTED]
    )
    since = {}
    for task_id, to, at in TaskEvent.objects.filter(task__in=tasks).values_list(
        "task_id", "to_status", "created_at"
    ):
        since[task_id, to] = max(at, since.get((task_id, to), at))
    needed = {}
    for task_id, number in (
        TaskDependency.objects.filter(task__in=tasks)
        .exclude(depends_on__status=TaskStatus.COMPLETED)
        .values_list("task_id", "depends_on__number")
    ):
        needed.setdefault(task_id, []).append(f"TSK-{number}")
    for task in tasks:
        label = f"TSK-{task.number} {task.title}"
        at = since.get((task.pk, task.status))
        if task.status == TaskStatus.BLOCKED:
            reason = f"waits for {', '.join(sorted(needed.get(task.pk, [])))}"
            found.append(_issue("task_blocked", task.pk, label, at, reason))
        else:
            found.append(_issue("task_failed", task.pk, label, at, task.result_note or None))

    for task in _late(now, product=product).order_by("number")[:MAX_LISTED]:
        label = f"TSK-{task.number} {task.title}"
        due = task.scheduled_at or task.deadline_at
        found.append(_issue("task_late", task.pk, label, due, task.status))

    problems = (
        Publication.objects.filter(
            product=product, status__in=(Sent.FAILED, Sent.UNCERTAIN, Sent.BLOCKED)
        )
        .select_related("content", "version")
        .order_by("-scheduled_at")[:MAX_LISTED]
    )
    for item in problems:
        label = f"CNT-{item.content.number} {item.version.title}"
        reason = item.failure_code or item.status
        found.append(
            _issue("publication_problem", item.content_id, label, item.scheduled_at, reason)
        )
    return found


def _approval_wait(product, span) -> dict:
    source = "mavio_audit_log"
    events = AuditEvent.objects.filter(workspace_id=product.workspace_id, product_id=product.pk)
    approved = list(
        events.filter(
            action=Action.CONTENT_APPROVED,
            created_at__gte=span.start,
            created_at__lt=span.end,
        ).values_list("target_id", "created_at")
    )
    submitted = {}
    if approved:
        rows = events.filter(
            action=Action.CONTENT_SUBMITTED, target_id__in={target for target, _ in approved}
        ).values_list("target_id", "created_at")
        for target, at in rows:
            submitted.setdefault(target, []).append(at)
    waits = []
    for target, at in approved:
        earlier = [sent for sent in submitted.get(target, []) if sent <= at]
        if earlier:
            waits.append((at - max(earlier)).total_seconds() / 3600)
    if not waits:
        return unavailable("no_approvals_after_review", source)
    return measured(round(sum(waits) / len(waits), 1), source)


def execution(product, span: Period) -> dict:
    now = timezone.now()
    planned = planned_tasks(product, span)
    past = Q(scheduled_at__lt=now) | Q(scheduled_at=None, deadline_at__lt=now)
    open_ = ~Q(status=TaskStatus.COMPLETED)
    rows = list(
        planned.values("status", "assignee_type").annotate(
            number=Count("pk"), late=Count("pk", filter=open_ & past)
        )
    )
    statuses = {status: 0 for status in TaskStatus.values if status != TaskStatus.CANCELLED}
    split = {kind: {"planned": 0, "completed": 0} for kind in AssigneeType.values}
    for row in rows:
        statuses[row["status"]] += row["number"]
        split[row["assignee_type"]]["planned"] += row["number"]
        if row["status"] == TaskStatus.COMPLETED:
            split[row["assignee_type"]]["completed"] += row["number"]
    cancelled = Task.objects.filter(
        _falls_in(span), product=product, status=TaskStatus.CANCELLED
    ).count()
    sent = _publication_counts(product, span)
    return {
        "period": span.as_data(),
        "time_zone": product.timezone,
        "as_of": _iso(now),
        "tasks": {
            "planned": sum(statuses.values()),
            "by_status": statuses,
            "late": sum(row["late"] for row in rows),
            "cancelled": cancelled,
            "by_assignee": split,
        },
        "publications": {
            "confirmed": sent["confirmed_of_due"],
            "failed": sent["failed"],
            "uncertain": sent["uncertain"],
            "blocked": sent["blocked"],
        },
        "posts_waiting_for_approval": _waiting(product=product).count(),
        "approval_wait_hours": _known(product, span, _approval_wait(product, span)),
        "bottlenecks": _bottlenecks(product, now),
        "rules": RULES,
    }


# Workspace


def workspace(products, first=None, last=None) -> list:
    """One row per product, each over its own days; nothing is added up across products.
    Queries grow with the time zones in use, not with the products."""
    basis = click_basis(products)
    zones = {}
    for product in products:
        zones.setdefault(product.timezone, []).append(product)
    rows = {}
    now = timezone.now()
    for group in zones.values():
        # A day that has not come yet in this time zone is left out for its products.
        today = times.today(group[0])
        span = chosen(group[0], first, min(last, today) if last else None)
        sent = dict(
            Publication.objects.filter(
                product__in=group,
                status=Sent.PUBLISHED,
                message_id__isnull=False,
                published_at__gte=span.start,
                published_at__lt=span.end,
            )
            .values_list("product_id")
            .annotate(number=Count("pk"))
        )
        clicks = dict(
            ClickDaily.objects.filter(product__in=group, day__range=(span.first, span.last))
            .values_list("product_id")
            .annotate(number=Sum("click"))
        )
        tasks = {
            row["product_id"]: row
            for row in Task.objects.filter(_falls_in(span), product__in=group)
            .exclude(status=TaskStatus.CANCELLED)
            .values("product_id")
            .annotate(
                planned=Count("pk"),
                completed=Count("pk", filter=Q(status=TaskStatus.COMPLETED)),
            )
        }
        for product in group:
            done = tasks.get(product.pk, {"planned": 0, "completed": 0})
            metrics = {
                "published_posts": measured(sent.get(product.pk, 0), LEDGER),
                "planned_tasks": measured(done["planned"], TASKS),
                "completed_tasks": measured(done["completed"], TASKS),
                "tracked_clicks": clicks_metric(basis[product.pk], clicks.get(product.pk, 0), span),
            }
            rows[product.pk] = {
                "product_id": str(product.pk),
                "name": product.name,
                "archived": product.status == "archived",
                "time_zone": product.timezone,
                "period": span.as_data(),
                **{name: _known(product, span, metric) for name, metric in metrics.items()},
            }

    def per_product(queryset) -> dict:
        return dict(queryset.values_list("product_id").annotate(number=Count("pk")))

    waiting = per_product(_waiting(product__in=products))
    stuck = per_product(
        Task.objects.filter(
            product__in=products, status__in=(TaskStatus.BLOCKED, TaskStatus.FAILED)
        )
    )
    broken = per_product(
        Publication.objects.filter(
            product__in=products, status__in=(Sent.FAILED, Sent.UNCERTAIN, Sent.BLOCKED)
        )
    )
    late = per_product(_late(now, product__in=products))
    for product in products:
        rows[product.pk] |= {
            "posts_waiting_for_approval": waiting.get(product.pk, 0),
            "execution_problems": {
                "blocked_or_failed_tasks": stuck.get(product.pk, 0),
                "late_tasks": late.get(product.pk, 0),
                "publication_problems": broken.get(product.pk, 0),
            },
        }
    return [rows[product.pk] for product in products]
