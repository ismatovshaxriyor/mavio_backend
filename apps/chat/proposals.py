"""The kinds of card: what a propose tool may ask for, and what confirming one does.

There is no kind that approves, publishes, schedules, sends, connects, or changes settings or
money. Preparing a card only reads. Confirming goes through the service a person uses, so its
permissions, limits and checks hold.
"""

import hashlib
import html
import json
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from rest_framework import serializers, status

from apps.ai.types import Tool
from apps.chat.models import ProposalKind
from apps.content import selectors as content
from apps.content import services as content_services
from apps.content import telegram
from apps.content.models import Content, PostType
from apps.content.serializers import ContentCreateSerializer
from apps.core.errors import APIError
from apps.strategy import plans, sections, selectors
from apps.strategy import services as strategy_services
from apps.strategy.models import PlanBrief, SectionSuggestion, VersionStatus, WeeklyPlan
from apps.strategy.serializers import PlanConfigSerializer
from apps.tasks import services as task_services
from apps.tasks import times
from apps.tasks.models import Priority, TaskType
from apps.tasks.serializers import TaskWriteSerializer
from apps.usage.services import ensure_available

K = ProposalKind
# Starting these calls the AI: a paused agent and a spent budget refuse them.
STARTS_AI = (K.WEEKLY_PLAN, K.STRATEGY_CHANGE)
TASK_TYPES = tuple(value for value in TaskType.values if value != TaskType.PUBLISHING)
SECTIONS = tuple(name for name in sections.SECTIONS if name != "period")
APPROVED_PLANS = ("active", "paused")


class Refused(Exception):
    """A card that cannot be made; the message is for the model."""


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskCard(_Arguments):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=2000)
    type: Literal[TASK_TYPES]
    priority: Literal[tuple(Priority.values)] = "medium"
    who: Literal["user", "mavio"] = Field("user", description="mavio: writing that Mavio does.")
    expected_output: str = Field("", max_length=500)
    for_telegram: bool = False
    deadline: date | None = None


class PostCard(_Arguments):
    title: str = Field(min_length=1, max_length=200, description="For the list; not sent.")
    text: str = Field(min_length=1, max_length=3500, description="The post as plain text.")
    post_type: Literal[tuple(PostType.values)] = "custom"


class PostChangeCard(_Arguments):
    number: int = Field(ge=1, le=1_000_000, description="The N of CNT-N.")
    title: str | None = Field(None, min_length=1, max_length=200)
    text: str | None = Field(
        None, min_length=1, max_length=3500, description="The whole new text, plain."
    )


class PlanCard(_Arguments):
    week_start: date | None = Field(None, description="A Monday; leave out for the next free one.")
    activity: Literal["light", "standard", "focused"] = "standard"
    focus: str = Field("", max_length=300)
    instructions: str = Field("", max_length=1000)


class StrategyCard(_Arguments):
    section: Literal[SECTIONS]
    instructions: str = Field(min_length=1, max_length=1000, description="What to change.")


def _html(text: str) -> str:
    return telegram.canonical(html.escape(text, quote=False))


# Preparing a card: (what would be created, what it rests on)


def _task(product, a: TaskCard):
    deadline = None
    if a.deadline:
        if a.deadline < times.today(product):
            raise Refused("The deadline is in the past.")
        end = datetime.combine(a.deadline, time(23, 59), ZoneInfo(product.timezone))
        deadline = end.isoformat()
    return {
        "title": a.title,
        "description": a.description,
        "type": a.type,
        "priority": a.priority,
        "assignee_type": a.who,
        "expected_output": a.expected_output,
        "channel": "telegram" if a.for_telegram else "none",
        "deadline_at": deadline,
    }, {}


def _content(product, a: PostCard):
    return {"title": a.title, "body": _html(a.text), "post_type": a.post_type, "pillar": ""}, {}


def _post(product, number):
    return content.contents(product).filter(number=number).first()


def _content_change(product, a: PostChangeCard):
    found = _post(product, a.number)
    if found is None:
        raise Refused("There is no post with this number.")
    if found.status == "published":
        raise Refused("A published post cannot be changed.")
    if a.title is None and a.text is None:
        raise Refused("Say what changes.")
    body = _html(a.text) if a.text is not None else found.body
    title = a.title or found.title
    if (title, body) == (found.title, found.body):
        raise Refused("This is what the post says already.")
    base = {"content_id": str(found.pk), "version": found.current_version}
    return {"title": title, "body": body}, base


def _weekly_plan(product, a: PlanCard):
    version = selectors.active_version(product)
    if version is None:
        raise Refused("There is no approved strategy to plan from.")
    try:
        week = plans.week_of(product, version, a.week_start)
    except (APIError, serializers.ValidationError):
        raise Refused("This week cannot be planned: not a Monday, over, or outside.") from None
    data = {
        "week_start": week.isoformat(),
        "activity": a.activity,
        "focus": a.focus,
        "instructions": a.instructions,
    }
    return data, {"strategy_version_id": str(version.pk)}


def _strategy_target(product):
    """The draft a change would go into, else the active version it would be copied from."""
    draft = selectors.versions(product, status=VersionStatus.DRAFT).first()
    return draft or selectors.active_version(product)


def _hash(value) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _strategy_base(product, section):
    target = _strategy_target(product)
    active = selectors.active_version(product)
    if target is None or not target.content.get(section):
        return None
    return {
        "active_id": str(active.pk) if active else None,
        "hash": _hash(target.content[section]),
    }


def _strategy_change(product, a: StrategyCard):
    base = _strategy_base(product, a.section)
    if base is None:
        raise Refused("The strategy has no such part to change yet.")
    return {"section": a.section, "instructions": a.instructions}, base


# What moved since the card was made


def is_stale(product, card) -> bool:
    if card.kind == K.CONTENT_CHANGE:
        found = Content.objects.filter(product=product, pk=card.base["content_id"]).first()
        return found is None or found.current_version != card.base["version"]
    if card.kind == K.STRATEGY_CHANGE:
        return _strategy_base(product, card.data["section"]) != card.base
    if card.kind == K.WEEKLY_PLAN:
        version = selectors.active_version(product)
        week = date.fromisoformat(card.data["week_start"])
        return (
            version is None
            or str(version.pk) != card.base["strategy_version_id"]
            or (week - times.today(product)).days < -6
            or WeeklyPlan.objects.filter(
                product=product, week_start=week, status__in=APPROVED_PLANS
            ).exists()
        )
    return False


def about(product, card) -> dict:
    """What a person has to see beside the fields before deciding."""
    if card.kind == K.CONTENT_CHANGE:
        found = content.contents(product).filter(pk=card.base["content_id"]).first()
        if found is None:
            return {}
        return {
            "post": f"CNT-{found.number}",
            "current_title": found.title,
            "current_body": found.body,
            # A new version is not approved, so a scheduled post leaves the schedule.
            "ends_approval": found.approval_id is not None,
        }
    if card.kind == K.WEEKLY_PLAN:
        version = selectors.active_version(product)
        return {"strategy": f"v{version.major}.{version.minor}" if version else None}
    if card.kind == K.STRATEGY_CHANGE:
        section = card.data["section"]
        target = _strategy_target(product)
        return {
            "section_name": sections.SECTIONS[section][0],
            "version": f"v{target.major}.{target.minor}" if target else None,
            "makes_new_draft": bool(target) and target.status != VersionStatus.DRAFT,
            "current": target.content.get(section) if target else None,
        }
    return {}


# What a person may change when confirming, validated as the ordinary endpoints do


class _TaskFields(TaskWriteSerializer):
    type = serializers.ChoiceField(choices=TASK_TYPES)

    def get_fields(self):
        fields = super().get_fields()
        fields.pop("depends_on")
        return fields


class _ContentFields(ContentCreateSerializer):
    def get_fields(self):
        fields = super().get_fields()
        fields.pop("task_id"), fields.pop("plan_id")
        return fields


class _ChangeFields(_ContentFields):
    def get_fields(self):
        fields = super().get_fields()
        return {name: fields[name] for name in ("title", "body")}


class _PlanFields(PlanConfigSerializer):
    def get_fields(self):
        fields = super().get_fields()
        return {name: fields[name] for name in ("activity", "focus", "instructions")}


class _StrategyFields(serializers.Serializer):
    instructions = serializers.CharField(max_length=1000)


_FIELDS = {
    K.TASK: _TaskFields,
    K.CONTENT: _ContentFields,
    K.CONTENT_CHANGE: _ChangeFields,
    K.WEEKLY_PLAN: _PlanFields,
    K.STRATEGY_CHANGE: _StrategyFields,
}


def edited(card, changes: dict) -> tuple[dict, dict]:
    """(the card's data with the changes, the same as validated values)."""
    serializer = _FIELDS[card.kind]()
    unknown = set(changes) - set(serializer.fields)
    if unknown:
        raise serializers.ValidationError(
            {"fields": [f"Cannot be changed: {', '.join(sorted(unknown))}."]}
        )
    data = {**card.data, **changes}
    serializer = _FIELDS[card.kind](
        data={name: value for name, value in data.items() if name in serializer.fields}
    )
    if not serializer.is_valid():
        raise serializers.ValidationError({"fields": serializer.errors})
    return data, dict(serializer.validated_data)


# Confirming: what was made, as {type, id, label, run_id}


def _made(kind, key, label, run_id=None) -> dict:
    return {
        "type": kind,
        "id": str(key) if key else None,
        "label": label[:200],
        "run_id": str(run_id) if run_id else None,
    }


def apply(user, product, card, data, values, *, ip) -> dict:
    """Call under the product lock, for an open card that is not stale."""
    if card.kind in STARTS_AI:
        ensure_available(product)
    if card.kind == K.TASK:
        task = task_services.create(user, product.pk, ip=ip, proposal_id=card.pk, **values)
        return _made("task", task.pk, f"TSK-{task.number} {task.title}")
    if card.kind == K.CONTENT:
        post = content_services.create(user, product.pk, proposal_id=card.pk, **values)
        return _made("content", post.pk, f"CNT-{post.number} {values['title']}")
    if card.kind == K.CONTENT_CHANGE:
        key, version = card.base["content_id"], card.base["version"]
        post = content_services.edit(
            user, product.pk, key, version=version, proposal_id=card.pk, **values
        )
        if post.current_version == version:
            raise serializers.ValidationError({"fields": ["Nothing would change."]})
        return _made("content", post.pk, f"CNT-{post.number} {values.get('title', '')}".strip())
    if card.kind == K.WEEKLY_PLAN:
        config = {**values, "week_start": date.fromisoformat(data["week_start"])}
        run = plans.generate(user, product.pk, config)
        PlanBrief.objects.filter(run_id=run.pk).update(proposal_id=card.pk)
        return _made("weekly_plan_generation", None, f"Week of {data['week_start']}", run.pk)
    target = _strategy_target(product)
    if target.status != VersionStatus.DRAFT:
        target = strategy_services.copy_version(user, product.pk, target.pk)
    suggestion = strategy_services.request_revision(
        user,
        product.pk,
        target.pk,
        section=data["section"],
        instructions=values["instructions"],
    )
    SectionSuggestion.objects.filter(pk=suggestion.pk).update(proposal_id=card.pk)
    label = f"Strategy v{target.major}.{target.minor}: {sections.SECTIONS[data['section']][0]}"
    run_id = SectionSuggestion.objects.values_list("run_id", flat=True).get(pk=suggestion.pk)
    return _made("strategy_version", target.pk, label, run_id)


# The tools


def _proposer(name, kind, description, arguments, prepare, label):
    return name, (Tool(name, description, arguments), kind, prepare, label)


PROPOSERS = dict(
    [
        _proposer(
            "propose_task",
            K.TASK,
            "Prepare a card for a new task. Creates nothing.",
            TaskCard,
            _task,
            "Task card",
        ),
        _proposer(
            "propose_post",
            K.CONTENT,
            "Prepare a card with a new post draft. Creates nothing.",
            PostCard,
            _content,
            "Post card",
        ),
        _proposer(
            "propose_post_change",
            K.CONTENT_CHANGE,
            "Prepare a card that changes an existing post. Changes nothing.",
            PostChangeCard,
            _content_change,
            "Post change card",
        ),
        _proposer(
            "propose_weekly_plan",
            K.WEEKLY_PLAN,
            "Prepare a card that, once confirmed, writes a draft plan of one week.",
            PlanCard,
            _weekly_plan,
            "Weekly plan card",
        ),
        _proposer(
            "propose_strategy_change",
            K.STRATEGY_CHANGE,
            "Prepare a card that, once confirmed, rewrites one part of the strategy as a"
            " suggestion on a draft.",
            StrategyCard,
            _strategy_change,
            "Strategy change card",
        ),
    ]
)


def stale_error():
    return APIError(
        "proposal_stale",
        "What this card was made for has changed. Ask again.",
        status.HTTP_409_CONFLICT,
    )
