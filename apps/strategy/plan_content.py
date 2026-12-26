"""What a weekly plan holds: the one definition for people's edits and for AI output."""

import datetime
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, ValidationError, model_validator
from rest_framework import serializers

from apps.strategy.sections import _Model, _text

Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{0,20}$")]
Clock = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class PlannedTask(_Model):
    key: Key = ""  # names the task within the plan; the server gives one if empty
    title: _text(200)
    description: _text(2000, 0) = ""
    type: Literal[
        "research",
        "content_creation",
        "content_review",
        "publishing",
        "performance_analysis",
        "strategy_review",
        "manual_action",
    ]
    priority: Literal["high", "medium", "low"] = "medium"
    date: datetime.date
    time: Clock | None = None  # in the product's time zone
    assignee_type: Literal["mavio", "user"] = "user"
    assignee_id: UUID | None = None
    channel: Literal["telegram", "none"] = "none"
    expected_output: _text(500, 0) = ""
    pillar: _text(100, 0) = ""
    depends_on: Annotated[list[Key], Field(max_length=10)] = []


class PlanContent(_Model):
    title: _text(150)
    objective: _text(300, 0) = ""
    summary: _text(2000, 0) = ""
    rationale: _text(2000, 0) = ""
    tasks: Annotated[list[PlannedTask], Field(max_length=30)] = []
    # What the reviewer should check; written by the server with a proposal.
    notes: Annotated[list[_text(500)], Field(max_length=10)] = []

    @model_validator(mode="after")
    def _links(self):
        check_links(self.tasks)
        return self


def check_links(tasks) -> None:
    """Keys differ, and dependencies point to other tasks of the list without a circle."""
    keys = [task.key for task in tasks if task.key]
    if len(set(keys)) != len(keys):
        raise ValueError("Task keys must differ.")
    needs = {task.key: task.depends_on for task in tasks if task.key}
    for task in tasks:
        if any(key not in needs or key == task.key or not key for key in task.depends_on):
            raise ValueError("A task can depend only on other tasks of the plan.")
    done, path = set(), set()

    def visit(key):
        if key in path:
            raise ValueError("Task dependencies must not form a circle.")
        if key not in done:
            path.add(key)
            for needed in needs[key]:
                visit(needed)
            path.discard(key)
            done.add(key)

    for key in needs:
        visit(key)


def with_keys(value: dict) -> dict:
    """Every task named, so that it can be depended on and found again."""
    taken = {task["key"] for task in value["tasks"]}
    number = 0
    for task in value["tasks"]:
        while not task["key"]:
            number += 1
            if f"t{number}" not in taken:
                task["key"] = f"t{number}"
                taken.add(task["key"])
    return value


def clean(value) -> dict:
    """As it is stored; a DRF ValidationError under `content` if it does not fit."""
    try:
        model = PlanContent.model_validate(value)
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, item['loc'])) or 'content'}: {item['msg']}"
            for item in error.errors()
        ]
        raise serializers.ValidationError({"content": problems[:20]}) from None
    return with_keys(model.model_dump(mode="json"))


def outside_week(content, week_start: datetime.date) -> bool:
    last = week_start + datetime.timedelta(days=6)
    return any(
        not week_start.isoformat() <= task["date"] <= last.isoformat() for task in content["tasks"]
    )


def content_hash(number: int, week_start, version_id, content) -> str:
    """Of exactly what a person sees and approves."""
    canonical = json.dumps(
        {
            "number": number,
            "week_start": week_start.isoformat(),
            "strategy_version": str(version_id),
            "content": content,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
