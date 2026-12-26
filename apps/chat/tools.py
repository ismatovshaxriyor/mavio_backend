"""The tools of a turn. All of them read; none takes a product, which comes from the run.

A call with a wrong name or wrong arguments, or one that fails, becomes an error result for the
model. It never ends the turn.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from apps.ai.types import Tool, ToolResult
from apps.chat import reading
from apps.content.selectors import STATUSES as POST_STATUSES
from apps.publishing.models import PublicationStatus
from apps.tasks.models import TaskStatus

logger = logging.getLogger(__name__)
MAX_RESULT = 12_000


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArguments(_Arguments):
    pass


class TaskArguments(_Arguments):
    status: Literal[tuple(TaskStatus.values)] | None = None


class CalendarArguments(_Arguments):
    days_back: int = Field(7, ge=0, le=60)
    days_ahead: int = Field(21, ge=0, le=60)


class PostListArguments(_Arguments):
    status: Literal[POST_STATUSES] | None = None


class PostArguments(_Arguments):
    number: int = Field(ge=1, le=1_000_000, description="The N of CNT-N.")


class PublicationArguments(_Arguments):
    status: Literal[tuple(PublicationStatus.values)] | None = None


class ClickArguments(_Arguments):
    period: Literal["last_7_days", "last_30_days", "all_time"] = "last_7_days"


@dataclass(frozen=True)
class Reader:
    tool: Tool
    label: str  # shown to the person while it runs
    read: Callable  # (product, **arguments) -> (data, sources)


def _reader(name, label, description, read, arguments=NoArguments) -> Reader:
    return Reader(Tool(name, description, arguments), label, read)


READERS = {
    reader.tool.name: reader
    for reader in (
        _reader(
            "product_knowledge",
            "Product knowledge",
            "The product: facts, which are confirmed and which not, audiences, brand.",
            reading.profile,
        ),
        _reader(
            "marketing_strategy",
            "Marketing strategy",
            "The active marketing strategy.",
            reading.current_strategy,
        ),
        _reader("weekly_plans", "Weekly plans", "The latest weekly plans.", reading.weekly_plans),
        _reader("tasks", "Tasks", "Tasks, newest first.", reading.task_list, TaskArguments),
        _reader(
            "calendar",
            "Calendar",
            "Tasks and scheduled posts around today.",
            reading.calendar,
            CalendarArguments,
        ),
        _reader("posts", "Posts", "Posts and their status.", reading.post_list, PostListArguments),
        _reader("post", "A post", "The text of one post.", reading.post, PostArguments),
        _reader(
            "publications",
            "Publications",
            "What was sent to Telegram or is waiting, with its clicks.",
            reading.publication_list,
            PublicationArguments,
        ),
        _reader(
            "link_clicks",
            "Link clicks",
            "Clicks on tracked links of a period. The only measured result there is.",
            reading.clicks,
            ClickArguments,
        ),
        _reader("goals", "Goals", "Marketing goals and what each has reached.", reading.goals),
    )
}
TOOLS = [reader.tool for reader in READERS.values()]


def as_data(value) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + " …(cut)"


def run(product, call) -> tuple[ToolResult, list, str | None, bool]:
    """(the result for the model, sources, label shown, whether it failed on our side)."""
    reader = READERS.get(call.name)
    if reader is None or call.input is None:
        wrong = "No such tool, or wrong arguments."
        return ToolResult(call.id, call.name, wrong, is_error=True), [], None, False
    try:
        data, sources = reader.read(product, **call.input.model_dump())
    except Exception as error:  # one broken read leaves a partial answer, not none
        logger.error("Chat tool %s failed: %s", call.name, type(error).__name__)
        broken = "This could not be read just now. Say so; do not guess it."
        return ToolResult(call.id, call.name, broken, is_error=True), [], reader.label, True
    return ToolResult(call.id, call.name, as_data(data)), sources, reader.label, False
